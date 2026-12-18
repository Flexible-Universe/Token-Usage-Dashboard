#!/usr/bin/env python3
# Token-Usage-Dashboard - lokales Dashboard fuer Claude-Code-Nutzungsdaten
# Copyright (C) 2026 Rolf Warnecke
#
# Dieses Programm ist freie Software: Sie koennen es unter den Bedingungen der
# GNU Affero General Public License, Version 3, weitergeben und/oder aendern.
# Es wird ohne jede Gewaehrleistung bereitgestellt; Einzelheiten in der Datei
# LICENSE oder unter <https://www.gnu.org/licenses/>.
"""Mischt einen frischen ccusage-Export in eine bestehende Archivdatei.

    ccusage-merge.py [--keep-larger] <neu.json> <bestehend.json> <ausgabe.json>

Der Wochenlauf exportiert ein rollierendes Fenster von LOOKBACK_DAYS Tagen.
Bei jedem Lauf wandert dessen Anfang weiter, vorne faellt ein Tag heraus. Wird
das Ergebnis einfach geschrieben, verliert das Archiv genau diesen Tag. Deshalb
wird der Export ueber die bestehende Datei gelegt statt sie zu ersetzen.

Dedupliziert wird wie im Dashboard (sources.py): Blocks ueber ``id``, Sessions
ueber ``sessionId``, der spaetere Export gewinnt. Traegt die Datei ein Feld
``totals``, wird es aus den zusammengefuehrten Zeilen neu summiert -- sonst
meldet check_extras() eine Abweichung zwischen Zeilensumme und totals.

--keep-larger is the mode for completed months (policy freeze). Claude Code
deletes old JSONL files, so a later export of a past month is smaller for its
first days but may be the only source of its last day. Days are merged one by
one (daily[] by period or date, projects{} by project and date), and of two
rows for the same day the one with more usage wins. If the export adds or
enlarges nothing, the script writes nothing and exits with UNVERAENDERT.
"""
import json
import sys

# Listenschluessel -> Feld, ueber das dedupliziert wird.
SCHEMATA = {
    "blocks": "id",
    "sessions": "sessionId",
    "session": "sessionId",
}

# Exit code for --keep-larger when the archive already holds everything.
UNVERAENDERT = 4

# Fields that identify a day; "period" is what ccusage daily writes.
TAGESFELDER = ("period", "date")

# Felder aus normalize_totals(); nur diese werden neu summiert.
TOTALS_FELDER = ("cacheCreationTokens", "cacheReadTokens", "inputTokens",
                 "outputTokens", "totalTokens", "totalCost")

# Erstes vorhandenes Feld bestimmt die Sortierung.
ZEITFELDER = ("startTime", "firstActivity", "lastActivity", "date")


def lade(pfad):
    with open(pfad, encoding="utf-8") as fh:
        daten = json.load(fh)
    if not isinstance(daten, dict):
        raise ValueError("Wurzelelement ist kein Objekt")
    return daten


def schema(daten):
    """Liefert (Listenschluessel, Dedupe-Feld) oder (None, None)."""
    for schluessel, feld in SCHEMATA.items():
        if isinstance(daten.get(schluessel), list):
            return schluessel, feld
    return None, None


def sortierschluessel(zeile):
    for feld in ZEITFELDER:
        wert = zeile.get(feld)
        if wert:
            return str(wert)
    return ""


def zusammenfuehren(alt_zeilen, neu_zeilen, feld):
    """Bestehende Zeilen zuerst, der neue Export ueberschreibt gleiche Schluessel."""
    nach_id = {}
    ohne_id = []
    for zeile in list(alt_zeilen) + list(neu_zeilen):
        if not isinstance(zeile, dict):
            continue
        schluessel = zeile.get(feld)
        if isinstance(schluessel, str) and schluessel:
            nach_id[schluessel] = zeile
        else:
            ohne_id.append(zeile)
    return sorted(nach_id.values(), key=sortierschluessel) + ohne_id


def tagesschluessel(zeile):
    for feld in TAGESFELDER:
        wert = zeile.get(feld)
        if isinstance(wert, str) and wert:
            return wert
    return None


def umfang(zeile):
    """Usage of a row: cost first, tokens break a tie in the cost."""
    werte = []
    for feld in ("totalCost", "totalTokens"):
        try:
            werte.append(float(zeile.get(feld, 0) or 0))
        except (TypeError, ValueError):
            werte.append(0.0)
    return tuple(werte)


def tageweise(alt_zeilen, neu_zeilen):
    """Merges per day, the larger row wins; returns (rows, number of gains).

    A tie goes to the archive: an identical day must not count as a gain,
    or every run would rewrite the frozen file.
    """
    nach_tag = {}
    ohne_tag = []
    for zeile in alt_zeilen:
        if not isinstance(zeile, dict):
            continue
        tag = tagesschluessel(zeile)
        if tag is None:
            ohne_tag.append(zeile)
        else:
            nach_tag[tag] = zeile
    gewinne = 0
    for zeile in neu_zeilen:
        if not isinstance(zeile, dict):
            continue
        tag = tagesschluessel(zeile)
        # Without a day the row cannot be matched; keeping only the archive
        # side is safer than appending a possible duplicate.
        if tag is None:
            continue
        bisher = nach_tag.get(tag)
        if bisher is None or umfang(zeile) > umfang(bisher):
            nach_tag[tag] = zeile
            gewinne += 1
    return sorted(nach_tag.values(), key=tagesschluessel) + ohne_tag, gewinne


def liste(daten, schluessel):
    wert = daten.get(schluessel)
    return wert if isinstance(wert, list) else []


def behalte_groessere(neu, alt):
    """--keep-larger: returns (result, number of gains) or None for no known schema."""
    ergebnis = dict(neu)
    if isinstance(neu.get("daily"), list):
        zeilen, gewinne = tageweise(liste(alt, "daily"), neu["daily"])
        ergebnis["daily"] = zeilen
    elif isinstance(neu.get("projects"), dict):
        alt_projekte = alt.get("projects") if isinstance(alt.get("projects"), dict) else {}
        projekte = {}
        gewinne = 0
        for name in sorted(set(alt_projekte) | set(neu["projects"])):
            alt_liste = alt_projekte.get(name)
            neu_liste = neu["projects"].get(name)
            projekte[name], plus = tageweise(
                alt_liste if isinstance(alt_liste, list) else [],
                neu_liste if isinstance(neu_liste, list) else [])
            gewinne += plus
        ergebnis["projects"] = projekte
        zeilen = [z for zs in projekte.values() for z in zs]
    else:
        return None
    if isinstance(neu.get("totals"), dict) or isinstance(alt.get("totals"), dict):
        ergebnis["totals"] = summiere(zeilen)
    return ergebnis, gewinne


def summiere(zeilen):
    totals = {}
    for feld in TOTALS_FELDER:
        werte = []
        for zeile in zeilen:
            if not isinstance(zeile, dict) or zeile.get("isGap"):
                continue
            try:
                werte.append(float(zeile.get(feld, 0) or 0))
            except (TypeError, ValueError):
                continue
        summe = sum(werte)
        totals[feld] = summe if feld == "totalCost" else int(summe)
    return totals


def _zeilenweise(neu, alt, schluessel, feld):
    """Merge the record list under schluessel and recompute the totals."""
    ergebnis = dict(neu)
    alt_zeilen = alt.get(schluessel) if isinstance(alt.get(schluessel), list) else []
    zeilen = zusammenfuehren(alt_zeilen, neu[schluessel], feld)
    ergebnis[schluessel] = zeilen
    if isinstance(neu.get("totals"), dict) or isinstance(alt.get("totals"), dict):
        ergebnis["totals"] = summiere(zeilen)
    uebernommen = len(zeilen) - len(neu[schluessel])
    print(f"{len(neu[schluessel])} exportiert, {uebernommen} aus dem Archiv "
          f"behalten, {len(zeilen)} gesamt")
    return ergebnis


def main():
    argumente = sys.argv[1:]
    groessere = bool(argumente) and argumente[0] == "--keep-larger"
    if groessere:
        argumente = argumente[1:]
    if len(argumente) != 3:
        sys.exit("Aufruf: ccusage-merge.py [--keep-larger] <neu.json> <bestehend.json> <ausgabe.json>")
    neu_pfad, alt_pfad, ziel_pfad = argumente

    try:
        neu = lade(neu_pfad)
    except (ValueError, OSError) as fehler:
        sys.exit(f"Export unbrauchbar: {fehler}")

    schluessel, feld = schema(neu)

    try:
        alt = lade(alt_pfad)
    except (ValueError, OSError):
        # Kein oder kein brauchbares Archiv: der Export gilt unveraendert.
        alt = {}

    ergebnis = dict(neu)
    tageweise_ergebnis = behalte_groessere(neu, alt) if groessere else None
    if tageweise_ergebnis is not None:
        ergebnis, gewinne = tageweise_ergebnis
        if alt and not gewinne:
            print("keine neuen oder groesseren Tage, Archiv bleibt")
            sys.exit(UNVERAENDERT)
        print(f"{gewinne} Tage aus dem Export uebernommen oder vergroessert")
    elif schluessel:
        ergebnis = _zeilenweise(neu, alt, schluessel, feld)
    else:
        print("kein bekanntes Listenschema, Export unveraendert uebernommen")

    with open(ziel_pfad, "w", encoding="utf-8") as fh:
        json.dump(ergebnis, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
