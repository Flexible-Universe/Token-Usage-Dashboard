# Token-Usage-Dashboard - lokales Dashboard fuer Claude-Code-Nutzungsdaten
# Copyright (C) 2026 Rolf Warnecke
#
# Dieses Programm ist freie Software: Sie koennen es unter den Bedingungen der
# GNU Affero General Public License, Version 3, weitergeben und/oder aendern.
# Es wird ohne jede Gewaehrleistung bereitgestellt; Einzelheiten in der Datei
# LICENSE oder unter <https://www.gnu.org/licenses/>.
"""Kennzahlen zu den Zusatzquellen aus sources.py.

Ergaenzt metrics.py, das ausschliesslich auf den Tagesdaten der
Monatsdateien arbeitet.
"""

from __future__ import annotations

import math
import statistics

import loader
import metrics

TOP_PROJECTS = 8
# Worktrees listed individually under a repository row; the rest is summed.
TOP_WORKTREES = 10
# Sentinel for the rest bucket. Not a string: every string could be a real
# project label, and the bucket would then silently swallow that project.
_OTHER = object()

# Every message key this module can emit. A new message needs an entry here
# and in every catalogue under static/i18n/, otherwise the dashboard shows
# the bare key in angle brackets. tests/test_i18n.py checks both directions.
MESSAGE_CODES = frozenset({
    "range.no_data",
    "range.empty",
    "range.partial",
})


def _calendar_axis(dates) -> list[str]:
    """Achse ueber alle Kalendertage von der ersten bis zur letzten Angabe.

    Fehlende Tage bleiben als Position erhalten und werden von den Aufrufern
    mit ``None`` gefuellt. Ohne das wuerde ein Diagramm zwei Tage nebeneinander
    zeichnen, zwischen denen in Wirklichkeit eine Luecke liegt. Dieselbe Regel
    gilt in ``metrics.daily_series`` und ``metrics.stacked_by_model``; der
    Kalenderhelfer wird von dort uebernommen statt verdoppelt.
    """
    known = sorted(set(dates))
    if not known:
        return []
    return metrics._calendar_labels(known[0], known[-1])


def _coverage_note(first: str | None, last: str | None, date_from: str | None,
                   date_to: str | None) -> tuple[str, dict]:
    """Message key and parameters; an empty key means the range is complete."""
    if first is None:
        return "range.no_data", {}
    no_overlap = (bool(date_from) and date_from > last) or (
        bool(date_to) and date_to < first
    )
    if no_overlap:
        return "range.empty", {"first": first, "last": last}
    missing_front = bool(date_from) and first > date_from
    missing_back = bool(date_to) and last < date_to
    if missing_front or missing_back:
        return "range.partial", {"first": first, "last": last}
    return "", {}


def coverage(dates: list[str], date_from: str | None,
             date_to: str | None) -> dict:
    """Compare the requested range with the range actually present.

    The result carries a message key and raw parameters instead of a
    finished sentence: only the frontend knows the active language.
    """
    first = min(dates) if dates else None
    last = max(dates) if dates else None
    note_code, note_params = _coverage_note(first, last, date_from, date_to)
    complete = not note_code
    return {"from": first, "to": last, "requestedFrom": date_from,
            "requestedTo": date_to, "complete": complete,
            "noteCode": note_code, "noteParams": note_params}


def _apply_models(row: dict, selected: set[str]) -> dict | None:
    """Rechnet eine Zeile auf die gewaehlten Modelle um. None heisst: faellt weg."""
    breakdowns = [b for b in row["modelBreakdowns"] if b["modelName"] in selected]
    if not breakdowns:
        return None
    subset = dict(row)
    subset["modelBreakdowns"] = breakdowns
    subset["modelsUsed"] = sorted({b["modelName"] for b in breakdowns})
    for field in loader.TOKEN_FIELDS:
        subset[field] = sum(b[field] for b in breakdowns)
    subset["totalTokens"] = sum(subset[field] for field in loader.TOKEN_FIELDS)
    subset["sumTokens"] = subset["totalTokens"]
    subset["totalCost"] = sum(b["cost"] for b in breakdowns)
    return subset


def filter_rows(rows: list[dict], date_from: str | None = None,
                date_to: str | None = None,
                models: list[str] | None = None) -> list[dict]:
    """Filtert nach Zeitraum und Modellen, analog zu metrics.filter_days."""
    selected = set(models) if models else None
    result: list[dict] = []
    for row in rows:
        if date_from and row["date"] < date_from:
            continue
        if date_to and row["date"] > date_to:
            continue
        if selected is None:
            result.append(row)
            continue
        subset = _apply_models(row, selected)
        if subset is not None:
            result.append(subset)
    return result


def _cost_per_million(cost: float, tokens: float) -> float | None:
    if not tokens:
        return None
    return cost / tokens * 1_000_000


def _group_by_repo(selected: list[dict]) -> dict[str, dict]:
    per_repo: dict[str, dict] = {}
    for row in selected:
        entry = per_repo.setdefault(row["repo"], {
            "project": row["repo"], "projectLabel": row["repoLabel"],
            "cost": 0.0, "tokens": 0, "dates": set(), "children": {},
        })
        child = entry["children"].setdefault(row["project"], {
            "project": row["project"], "projectLabel": row["projectLabel"],
            "worktreeLabel": row["worktreeLabel"],
            "isMain": row["worktreeLabel"] is None,
            "cost": 0.0, "tokens": 0, "dates": set(),
        })
        for target in (entry, child):
            target["cost"] += row["totalCost"]
            target["tokens"] += row["totalTokens"]
            target["dates"].add(row["date"])
    return per_repo


def _finish_entry(entry: dict, total_cost: float) -> dict:
    return {
        "project": entry["project"],
        "projectLabel": entry["projectLabel"],
        "cost": entry["cost"],
        "share": entry["cost"] / total_cost if total_cost else 0.0,
        "tokens": entry["tokens"],
        "days": len(entry["dates"]),
        "costPerMillion": _cost_per_million(entry["cost"], entry["tokens"]),
    }


def _worktree_children(entry: dict, worktrees: list[dict],
                       total_cost: float) -> list[dict]:
    children = [dict(_finish_entry(c, total_cost), worktreeLabel=c["worktreeLabel"],
                     isMain=True)
                for c in entry["children"].values() if c["isMain"]]
    children += [dict(_finish_entry(c, total_cost), worktreeLabel=c["worktreeLabel"],
                      isMain=False)
                 for c in worktrees[:TOP_WORKTREES]]
    hidden = worktrees[TOP_WORKTREES:]
    if hidden:
        hidden_cost = sum(c["cost"] for c in hidden)
        children.append({
            "isRest": True, "count": len(hidden),
            "cost": hidden_cost,
            "tokens": sum(c["tokens"] for c in hidden),
            "share": hidden_cost / total_cost if total_cost else 0.0,
            "days": None, "costPerMillion": None,
        })
    return children


def _repo_table(per_repo: dict[str, dict], total_cost: float) -> list[dict]:
    table = []
    for entry in sorted(per_repo.values(), key=lambda e: -e["cost"]):
        line = _finish_entry(entry, total_cost)
        worktrees = sorted(
            (c for c in entry["children"].values() if not c["isMain"]),
            key=lambda c: (-c["cost"], c["project"]))
        if worktrees:
            line["children"] = _worktree_children(entry, worktrees, total_cost)
        table.append(line)
    return table


def _stacked_datasets(selected: list[dict], table: list[dict],
                      labels: list[str]) -> list[dict]:
    top = [t["projectLabel"] for t in table[:TOP_PROJECTS]]
    rest = [t["projectLabel"] for t in table[TOP_PROJECTS:]]
    buckets = {name: {"cost": {}, "tokens": {}} for name in top}
    if rest:
        buckets[_OTHER] = {"cost": {}, "tokens": {}}
    for row in selected:
        name = row["repoLabel"] if row["repoLabel"] in buckets else _OTHER
        bucket = buckets[name]
        bucket["cost"][row["date"]] = bucket["cost"].get(row["date"], 0.0) + row["totalCost"]
        bucket["tokens"][row["date"]] = bucket["tokens"].get(row["date"], 0) + row["totalTokens"]

    datasets = []
    for name in [*top, *([_OTHER] if rest else [])]:
        bucket = buckets[name]
        datasets.append({
            "label": "" if name is _OTHER else name,
            "isOther": name is _OTHER,
            "cost": [bucket["cost"].get(d) for d in labels],
            "tokens": [bucket["tokens"].get(d) for d in labels],
        })
    return datasets


def project_insights(rows: list[dict], date_from: str | None = None,
                     date_to: str | None = None,
                     models: list[str] | None = None) -> dict:
    """KPIs, gestapelte Tagesreihe und Tabelle je Repository."""
    cov = coverage([r["date"] for r in rows], date_from, date_to)
    selected = filter_rows(rows, date_from, date_to, models)

    per_repo = _group_by_repo(selected)
    total_cost = sum(e["cost"] for e in per_repo.values())
    table = _repo_table(per_repo, total_cost)
    labels = _calendar_axis(r["date"] for r in selected)
    datasets = _stacked_datasets(selected, table, labels)

    top_entry = table[0] if table else None
    kpis = {
        "projectCount": len(table),
        "topProject": top_entry["projectLabel"] if top_entry else None,
        "topProjectCost": top_entry["cost"] if top_entry else 0.0,
        "topProjectShare": top_entry["share"] if top_entry else 0.0,
        "totalCost": total_cost,
        "totalTokens": sum(e["tokens"] for e in per_repo.values()),
        "days": len({r["date"] for r in selected}),
    }
    return {"kpis": kpis, "stacked": {"labels": labels, "datasets": datasets},
            "table": table, "coverage": cov}


SESSION_PAGE_SIZE = 50
# Sort key of the API -> field of the session row.
SESSION_SORT_FIELDS = {
    "start": "first", "duration": "durationMinutes", "project": "projectLabel",
    "cost": "totalCost", "tokens": "totalTokens",
}
HISTOGRAM_BOUNDS = (0.10, 1.0, 5.0, 20.0, 50.0)
# The class bounds are closed on the left: a value of exactly 50 goes into
# the top class, not the one below. The label says so. The labels
# themselves are built in the frontend, which is the only side that knows
# the active language and its number format.


def _histogram(costs: list[float]) -> dict:
    """Cost classes. The median alone hides the skew of the distribution."""
    counts = [0] * (len(HISTOGRAM_BOUNDS) + 1)
    sums = [0.0] * (len(HISTOGRAM_BOUNDS) + 1)
    for value in costs:
        index = len(HISTOGRAM_BOUNDS)
        for position, bound in enumerate(HISTOGRAM_BOUNDS):
            if value < bound:
                index = position
                break
        counts[index] += 1
        sums[index] += value
    return {"bounds": list(HISTOGRAM_BOUNDS), "counts": counts, "cost": sums}


def _sorted_sessions(selected: list[dict], key: str, direction: str) -> list[dict]:
    """Sort with None last in both directions and sessionId ascending on ties."""
    field = SESSION_SORT_FIELDS[key]

    def value(row):
        v = row[field]
        return v.casefold() if isinstance(v, str) else v

    # Two stable passes: the tie-break must not flip with the direction.
    ordered = sorted(selected, key=lambda r: r["sessionId"])
    present = sorted((r for r in ordered if r[field] is not None), key=value,
                     reverse=direction == "desc")
    return present + [r for r in ordered if r[field] is None]


def session_insights(rows: list[dict], date_from: str | None = None,
                     date_to: str | None = None,
                     models: list[str] | None = None, *,
                     project: str = "", sort: str = "cost",
                     dir: str = "desc", page: int = 1) -> dict:
    """KPIs, one sorted page of sessions and the cost distribution."""
    cov = coverage([r["date"] for r in rows], date_from, date_to)
    in_range = filter_rows(rows, date_from, date_to, models)

    # Built before the project filter, otherwise the choice list would
    # shrink to the selected entry.
    counts: dict[str, dict] = {}
    for r in in_range:
        entry = counts.setdefault(r["project"], {
            "project": r["project"], "projectLabel": r["projectLabel"],
            "sessions": 0})
        entry["sessions"] += 1
    projects = sorted(counts.values(),
                      key=lambda e: (e["projectLabel"].casefold(), e["project"]))

    selected = [r for r in in_range if r["project"] == project] if project \
        else in_range

    costs = [r["totalCost"] for r in selected]
    durations = [r["durationMinutes"] for r in selected
                 if r["durationMinutes"] is not None]
    top_session = min(selected,
                      key=lambda r: (-r["totalCost"], r["sessionId"]),
                      default=None)

    total = len(selected)
    pages = max(1, math.ceil(total / SESSION_PAGE_SIZE))
    number = min(page, pages)
    start = (number - 1) * SESSION_PAGE_SIZE
    ordered = _sorted_sessions(selected, sort, dir)
    shown = [
        {
            "sessionId": r["sessionId"],
            "project": r["project"],
            "projectLabel": r["projectLabel"],
            "first": r["first"],
            "last": r["last"],
            "durationMinutes": r["durationMinutes"],
            "cost": r["totalCost"],
            "tokens": r["totalTokens"],
            "modelsUsed": r["modelsUsed"],
            "costPerMillion": _cost_per_million(r["totalCost"], r["totalTokens"]),
        }
        for r in ordered[start:start + SESSION_PAGE_SIZE]
    ]

    kpis = {
        "sessionCount": len(selected),
        "medianCost": statistics.median(costs) if costs else None,
        "maxCost": max(costs) if costs else None,
        "maxSessionId": top_session["sessionId"] if top_session else None,
        "maxSessionProject": top_session["projectLabel"] if top_session else None,
        "medianDurationMinutes":
            round(statistics.median(durations)) if durations else None,
        "totalCost": sum(costs),
        "totalTokens": sum(r["totalTokens"] for r in selected),
    }
    return {"kpis": kpis, "rows": shown, "projects": projects,
            "page": {"number": number, "size": SESSION_PAGE_SIZE,
                     "total": total, "pages": pages},
            "sort": {"key": sort, "dir": dir}, "project": project,
            "histogram": _histogram(costs), "coverage": cov}


def block_insights(rows: list[dict], date_from: str | None = None,
                   date_to: str | None = None) -> dict:
    """KPIs und Zeitleiste der 5-Stunden-Bloecke.

    Kein Modellfilter: die Quelle liefert je Block nur ``models[]`` ohne
    Kostenaufteilung.
    """
    cov = coverage([r["date"] for r in rows], date_from, date_to)
    selected = [r for r in rows
                if (not date_from or r["date"] >= date_from)
                and (not date_to or r["date"] <= date_to)]

    real = [r for r in selected if not r["isGap"]]
    gaps = [r for r in selected if r["isGap"]]
    costs = [r["cost"] for r in real]

    used_minutes = sum(r["durationMinutes"] or 0 for r in real)
    gap_minutes = sum(r["durationMinutes"] or 0 for r in gaps)
    span = used_minutes + gap_minutes

    top_block = max(real, key=lambda r: r["cost"]) if real else None
    active = next((r for r in selected if r["isActive"]), None)

    points = [
        {
            "id": r["id"],
            "start": r["start"],
            "end": r["end"],
            "isGap": r["isGap"],
            "isActive": r["isActive"],
            "cost": None if r["isGap"] else r["cost"],
            "tokens": None if r["isGap"] else r["totalTokens"],
            "burnRate": r["burnRateCostPerHour"],
            "durationMinutes": r["durationMinutes"],
        }
        for r in selected
    ]

    kpis = {
        "blockCount": len(real),
        "gapCount": len(gaps),
        "maxCost": max(costs) if costs else None,
        "maxBlockStart": top_block["start"] if top_block else None,
        "meanCost": sum(costs) / len(costs) if costs else None,
        "activeShare": used_minutes / span if span else None,
        "totalCost": sum(costs),
        "totalTokens": sum(r["totalTokens"] for r in real),
    }
    active_out = None
    if active is not None:
        active_out = {
            "id": active["id"],
            "start": active["start"],
            "end": active["end"],
            "cost": active["cost"],
            "burnRate": active["burnRateCostPerHour"],
            "projectionCost": active["projectionCost"],
            "projectionTokens": active["projectionTokens"],
            "projectionRemainingMinutes": active["projectionRemainingMinutes"],
        }
    return {"kpis": kpis, "timeline": {"points": points}, "active": active_out,
            "coverage": cov, "modelFilterSupported": False}


def _rtk_daily(selected: list[dict], labels: list[str]) -> tuple[list, list]:
    """Saved tokens and savings rate per calendar day, None on gaps."""
    by_date = {r["date"]: r for r in selected}
    daily_saved = []
    daily_rate = []
    for day in labels:
        entry = by_date.get(day)
        if entry is None:
            daily_saved.append(None)
            daily_rate.append(None)
        else:
            daily_saved.append(entry["saved_tokens"])
            daily_rate.append(
                entry["saved_tokens"] / entry["input_tokens"]
                if entry["input_tokens"] else None
            )
    return daily_saved, daily_rate


def _rtk_months(selected: list[dict]) -> list[dict]:
    by_month: dict[str, dict] = {}
    for row in selected:
        bucket = by_month.setdefault(row["month"], {
            "month": row["month"], "commands": 0, "inputTokens": 0,
            "savedTokens": 0,
        })
        bucket["commands"] += row["commands"]
        bucket["inputTokens"] += row["input_tokens"]
        bucket["savedTokens"] += row["saved_tokens"]
    months = [by_month[key] for key in sorted(by_month)]
    for bucket in months:
        bucket["savingsRate"] = (
            bucket["savedTokens"] / bucket["inputTokens"]
            if bucket["inputTokens"] else None
        )
    return months


def rtk_insights(rows: list[dict], date_from: str | None = None,
                 date_to: str | None = None) -> dict:
    """KPIs, Tagesreihe und Monatssummen der rtk-Ersparnis.

    Kein Modellfilter: die Quelle kennt keine Modelle. Die Sparquote wird
    genau einmal aus den Summen ueber den gefilterten Zeitraum gerechnet
    (Summe ``saved_tokens`` durch Summe ``input_tokens``), nicht als Mittel
    der Tagesquoten -- sonst wuerde sie mit der Filterstellung springen.
    Dieselbe Regel gilt fuer die Sparquote je Monat in ``months``: Summe je
    Monat durch Summe je Monat, nicht das Mittel der Tagesquoten.
    """
    cov = coverage([r["date"] for r in rows], date_from, date_to)
    selected = [r for r in rows
                if (not date_from or r["date"] >= date_from)
                and (not date_to or r["date"] <= date_to)]

    total_saved = sum(r["saved_tokens"] for r in selected)
    total_input = sum(r["input_tokens"] for r in selected)
    total_commands = sum(r["commands"] for r in selected)
    total_time = sum(r["total_time_ms"] for r in selected)

    kpis = {
        "savedTokens": total_saved if selected else None,
        "savingsRate": (total_saved / total_input) if total_input else None,
        "commands": total_commands if selected else None,
        "savedTokensPerCommand":
            (total_saved / total_commands) if total_commands else None,
        "totalTimeMs": total_time if selected else None,
        "avgTimeMsPerCommand":
            (total_time / total_commands) if total_commands else None,
    }

    labels = _calendar_axis(r["date"] for r in selected)
    daily_saved, daily_rate = _rtk_daily(selected, labels)
    months = _rtk_months(selected)

    return {
        "kpis": kpis,
        "daily": {"labels": labels, "savedTokens": daily_saved,
                  "savingsRate": daily_rate},
        "months": months,
        "coverage": cov,
        "modelFilterSupported": False,
    }


_EMPTY = {"agents": {}}


def agent_series(split: list[dict]) -> dict:
    """Formt sources.agent_split in eine Chart-Struktur um.

    ``firstAgentsDate`` ist der erste Tag, an dem die Aufteilung aus dem Feld
    ``agents`` stammt statt aus der Modellheuristik. Das UI benennt damit die
    Umschaltstelle in der Fussnote.
    """
    labels = _calendar_axis(entry["date"] for entry in split)
    by_date = {entry["date"]: entry for entry in split}
    names = sorted({name for entry in split for name in entry["agents"]})
    series = []
    for name in names:
        series.append({
            "label": name,
            "cost": [by_date.get(d, _EMPTY)["agents"].get(name, {}).get("cost")
                     for d in labels],
            "tokens": [by_date.get(d, _EMPTY)["agents"].get(name, {}).get("tokens")
                       for d in labels],
        })
    first_agents = next((e["date"] for e in split if e["source"] == "agents"), None)
    return {"labels": labels, "datasets": series,
            "sources": [by_date[d]["source"] if d in by_date else None
                        for d in labels],
            "firstAgentsDate": first_agents}
