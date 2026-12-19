"""Tests fuer sources.py: Einlesen der daily- und weekly-Zusatzquellen."""

from __future__ import annotations

import contextlib
import inspect
import json
import os
import time
import typing
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tests.helpers import (  # noqa: F401 - setzt sys.path
    BASE_DIR, breakdown, new_day, project_day, write_projects, write_week,
)

import insights
import loader
import sources

NEEDS_TZSET = unittest.skipUnless(
    hasattr(time, "tzset"), "time.tzset() gibt es auf dieser Plattform nicht.")


@contextlib.contextmanager
def fixed_timezone(name: str):
    """Setzt die Zeitzone des Prozesses fest und stellt sie danach zurueck.

    Ohne das haengt jede Aussage ueber ein Ortszeit-Datum an der Zeitzone der
    ausfuehrenden Maschine und der Test belegt nichts.
    """
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


class LabelTests(unittest.TestCase):
    def test_gemeinsames_praefix_faellt_weg(self):
        keys = [
            "-home-devuser-projekte-alpha",
            "-home-devuser-projekte-beta-tool",
            "-home-devuser-ablage-export-daten",
        ]
        self.assertEqual(
            sources.assign_labels(keys),
            {
                "-home-devuser-projekte-alpha": "projekte-alpha",
                "-home-devuser-projekte-beta-tool": "projekte-beta-tool",
                "-home-devuser-ablage-export-daten": "ablage-export-daten",
            },
        )

    def test_bindestrich_im_verzeichnisnamen_bleibt_erhalten(self):
        keys = [
            "-home-du-projekte-beta-tool",
            "-home-du-projekte-alpha",
        ]
        self.assertEqual(
            sources.assign_labels(keys)["-home-du-projekte-beta-tool"],
            "beta-tool",
        )

    def test_einzelnes_projekt_behaelt_letztes_segment(self):
        keys = ["-home-devuser-projekte-alpha"]
        self.assertEqual(sources.assign_labels(keys), {keys[0]: "alpha"})

    def test_leere_liste(self):
        self.assertEqual(sources.assign_labels([]), {})


class FindFilesTests(unittest.TestCase):
    def test_findet_nur_passende_dateien_sortiert(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "blocks"
            sub.mkdir()
            for name in ("2026-W36.json", "2026-W35.json", "notiz.txt",
                         "2026-09.json"):
                (sub / name).write_text("{}", encoding="utf-8")
            found = sources.find_source_files(
                Path(tmp), "blocks", sources.WEEK_FILE_RE
            )
            self.assertEqual([p.name for p in found],
                             ["2026-W35.json", "2026-W36.json"])

    def test_fehlendes_verzeichnis_ist_kein_fehler(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(
                sources.find_source_files(Path(tmp), "blocks",
                                          sources.WEEK_FILE_RE),
                [],
            )


class WorktreeParentTests(unittest.TestCase):
    REPO = "-home-du-projekte-alpha"

    def test_pattern_a_claude_worktrees(self):
        key = self.REPO + "--claude-worktrees-feature-x"
        self.assertEqual(sources.worktree_parent(key, {self.REPO, key}),
                         (self.REPO, "feature-x"))

    def test_pattern_b_double_dash_worktrees(self):
        key = self.REPO + "--worktrees-feature-x"
        self.assertEqual(sources.worktree_parent(key, {self.REPO, key}),
                         (self.REPO, "feature-x"))

    def test_pattern_c_single_dash_worktrees(self):
        key = self.REPO + "-worktrees-feature-x"
        self.assertEqual(sources.worktree_parent(key, {self.REPO, key}),
                         (self.REPO, "feature-x"))

    def test_unknown_prefix_keeps_key_whole(self):
        for suffix in ("--claude-worktrees-x", "--worktrees-x", "-worktrees-x"):
            key = self.REPO + suffix
            self.assertEqual(sources.worktree_parent(key, {key}), (key, None))

    def test_repo_name_containing_marker_stays_whole(self):
        key = "-x-my-worktrees-tool"
        self.assertEqual(sources.worktree_parent(key, {key}), (key, None))

    def test_plain_key_is_not_a_worktree(self):
        self.assertEqual(sources.worktree_parent(self.REPO, {self.REPO}),
                         (self.REPO, None))

    def test_marker_order_prevents_trailing_dash_repo(self):
        # Only "<repo>-" is known besides the real repo: the longer marker
        # must win, otherwise the key would split at "-worktrees-".
        key = self.REPO + "--claude-worktrees-x"
        known = {self.REPO, self.REPO + "-", key}
        self.assertEqual(sources.worktree_parent(key, known),
                         (self.REPO, "x"))


class LoadProjectsTests(unittest.TestCase):
    def _fixture(self, tmp):
        write_projects(Path(tmp), "2026-09", {
            "-home-du-projekte-alpha": [
                project_day("2026-09-01", "-home-du-projekte-alpha",
                            [breakdown("claude-opus-5", 10, 100, 20, 30, 2.5)]),
                project_day("2026-09-02", "-home-du-projekte-alpha",
                            [breakdown("gpt-5.6-sol", 1, 10, 2, 3, 0.5)]),
            ],
            "-home-du-projekte-beta-tool": [
                project_day("2026-09-01", "-home-du-projekte-beta-tool",
                            [breakdown("claude-sonnet-5", 5, 50, 10, 15, 1.0)]),
            ],
        })

    def test_flache_zeilen_mit_label(self):
        with TemporaryDirectory() as tmp:
            self._fixture(tmp)
            result = sources.load_projects(Path(tmp))
            self.assertEqual(len(result["rows"]), 3)
            self.assertEqual(result["errors"], [])
            labels = {r["projectLabel"] for r in result["rows"]}
            self.assertEqual(labels, {"alpha", "beta-tool"})
            first = result["rows"][0]
            self.assertEqual(first["date"], "2026-09-01")
            self.assertEqual(first["month"], "2026-09")
            self.assertEqual(first["sourceFile"], "2026-09.json")
            self.assertEqual(first["sumTokens"], first["totalTokens"])

    def test_worktree_assignment_across_month_files(self):
        repo = "-home-du-projekte-alpha"
        wt = repo + "--claude-worktrees-feat"
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-08", {
                repo: [project_day("2026-08-30", repo,
                                   [breakdown("claude-opus-5", 1, 1, 1, 1, 1.0)])],
            })
            write_projects(Path(tmp), "2026-09", {
                wt: [project_day("2026-09-01", wt,
                                 [breakdown("claude-opus-5", 1, 1, 1, 1, 1.0)])],
            })
            rows = sources.load_projects(Path(tmp))["rows"]
            by_project = {r["project"]: r for r in rows}
            self.assertEqual(by_project[repo]["repo"], repo)
            self.assertIsNone(by_project[repo]["worktreeLabel"])
            self.assertEqual(by_project[wt]["repo"], repo)
            self.assertEqual(by_project[wt]["worktreeLabel"], "feat")
            self.assertEqual(by_project[repo]["repoLabel"],
                             by_project[wt]["repoLabel"])
            self.assertEqual(by_project[wt]["projectLabel"],
                             sources.assign_labels([repo, wt])[wt])

    def test_worktree_without_known_repo_stays_own_repo(self):
        wt = "-home-du-projekte-alpha--worktrees-feat"
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-09", {
                wt: [project_day("2026-09-01", wt,
                                 [breakdown("claude-opus-5", 1, 1, 1, 1, 1.0)])],
            })
            row = sources.load_projects(Path(tmp))["rows"][0]
            self.assertEqual(row["repo"], wt)
            self.assertIsNone(row["worktreeLabel"])

    def test_zeilen_sind_nach_datum_sortiert(self):
        with TemporaryDirectory() as tmp:
            self._fixture(tmp)
            dates = [r["date"] for r in sources.load_projects(Path(tmp))["rows"]]
            self.assertEqual(dates, sorted(dates))

    def test_breakdowns_bekommen_agent(self):
        with TemporaryDirectory() as tmp:
            self._fixture(tmp)
            rows = sources.load_projects(Path(tmp))["rows"]
            agents = {b["agent"] for r in rows for b in r["modelBreakdowns"]}
            self.assertEqual(agents, {"claude", "codex"})

    def test_fehlendes_verzeichnis_liefert_leer(self):
        with TemporaryDirectory() as tmp:
            result = sources.load_projects(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["errors"], [])

    def test_kaputte_datei_wird_gemeldet(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "projects"
            sub.mkdir()
            (sub / "2026-09.json").write_text("{kein json", encoding="utf-8")
            result = sources.load_projects(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(len(result["errors"]), 1)
            self.assertIn("2026-09.json", result["errors"][0]["file"])

    def test_fehlendes_feld_projects_wird_gemeldet(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "projects"
            sub.mkdir()
            (sub / "2026-09.json").write_text('{"totals": {}}', encoding="utf-8")
            result = sources.load_projects(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["errors"][0]["code"],
                             "source.projects.not_an_object")
            self.assertFalse(result["files"][0]["accepted"])

    def test_eintrag_ohne_datum_wird_uebersprungen(self):
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [
                    {"project": "-a-b", "totalCost": 1.0, "totalTokens": 10,
                     "inputTokens": 1, "outputTokens": 2,
                     "cacheCreationTokens": 3, "cacheReadTokens": 4,
                     "modelsUsed": [], "modelBreakdowns": []},
                ],
            }, totals={"inputTokens": 1, "outputTokens": 2,
                       "cacheCreationTokens": 3, "cacheReadTokens": 4,
                       "totalTokens": 10, "totalCost": 1.0})
            result = sources.load_projects(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(len(result["errors"]), 1)


def _session(sid, project, first, last, cost, breakdowns):
    entry = {"sessionId": sid, "projectPath": project,
             "firstActivity": first, "lastActivity": last}
    entry.update(_aggregate_for_test(breakdowns))
    entry["totalCost"] = cost
    entry["modelsUsed"] = sorted({b["modelName"] for b in breakdowns})
    entry["modelBreakdowns"] = breakdowns
    return entry


def _aggregate_for_test(breakdowns):
    fields = ("inputTokens", "outputTokens", "cacheCreationTokens",
              "cacheReadTokens")
    values = {f: sum(b[f] for b in breakdowns) for f in fields}
    values["totalTokens"] = sum(values[f] for f in fields)
    return values


class LoadSessionsTests(unittest.TestCase):
    def test_normalisiert_dauer_und_label(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-home-du-projekte-alpha",
                         "2026-08-22T16:35:56.679Z", "2026-08-23T05:44:45.421Z",
                         158.06, [breakdown("claude-opus-5", 1, 2, 3, 4, 158.06)]),
                _session("s2", "-home-du-projekte-beta-tool",
                         "2026-09-01T10:00:00.000Z", "2026-09-01T10:30:00.000Z",
                         2.0, [breakdown("claude-sonnet-5", 1, 2, 3, 4, 2.0)]),
            ])
            with fixed_timezone("Europe/Berlin"):
                rows = sources.load_sessions(Path(tmp))["rows"]
            self.assertEqual(len(rows), 2)
            by_id = {r["sessionId"]: r for r in rows}
            self.assertEqual(by_id["s1"]["date"], "2026-08-22")
            self.assertEqual(by_id["s1"]["durationMinutes"], 788)
            self.assertEqual(by_id["s2"]["durationMinutes"], 30)
            self.assertEqual(by_id["s2"]["projectLabel"], "beta-tool")

    def test_doppelte_session_id_letzte_datei_gewinnt(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
            write_week(Path(tmp), "sessions", "2026-W35", "sessions", [
                _session("s1", "-a-b", "2026-08-20T00:00:00.000Z",
                         "2026-08-20T01:00:00.000Z", 1.0, bd)])
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-08-20T00:00:00.000Z",
                         "2026-08-20T02:00:00.000Z", 9.0, bd)])
            rows = sources.load_sessions(Path(tmp))["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["durationMinutes"], 120)
            self.assertEqual(rows[0]["sourceFile"], "2026-W36.json")

    @NEEDS_TZSET
    def test_datum_folgt_der_ortszeit_nicht_der_utc_zeit(self):
        """Gefiltert wird nach dem Ortszeit-Datum, nicht nach dem UTC-Datum.

        Die Tabelle zeigt den Zeitstempel per toLocaleString in Ortszeit. Ohne
        die Umrechnung wuerde eine Session als 22.08. gefiltert, waehrend die
        Tabelle 23.08. anzeigt. Der Zeitstempel selbst bleibt UTC.
        """
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-08-22T23:30:00.000Z",
                         "2026-08-22T23:45:00.000Z", 1.0, bd)])
            with fixed_timezone("Europe/Berlin"):
                berlin = sources.load_sessions(Path(tmp))["rows"][0]
            with fixed_timezone("America/Los_Angeles"):
                west = sources.load_sessions(Path(tmp))["rows"][0]
        self.assertEqual(berlin["date"], "2026-08-23")
        self.assertEqual(west["date"], "2026-08-22")
        self.assertEqual(berlin["first"], "2026-08-22T23:30:00.000Z")
        self.assertEqual(west["first"], "2026-08-22T23:30:00.000Z")

    @NEEDS_TZSET
    def test_session_vom_21_august_aus_w36_faellt_in_den_augustfilter(self):
        """Wochendateien decken nicht die Woche ab, die ihr Name nennt.

        Der Export ruft ``blocks --json -s 20260821`` auf, weshalb
        2026-W36.json Daten ab dem 21.08. traegt. Gefiltert wird deshalb nach
        dem Zeitstempel im Datensatz, nie nach dem Dateinamen. Ein Filter auf
        August muss diese Session finden, obwohl W36 in den September faellt.
        """
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 7.0)]
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("frueh", "-a-b", "2026-08-21T04:13:00.000Z",
                         "2026-08-21T05:00:00.000Z", 7.0, bd),
                _session("spaet", "-a-b", "2026-09-04T17:18:00.000Z",
                         "2026-09-04T17:30:00.000Z", 3.0, bd),
            ])
            with fixed_timezone("Europe/Berlin"):
                rows = sources.load_sessions(Path(tmp))["rows"]
                august = insights.filter_rows(rows, "2026-08-01", "2026-08-31")
        self.assertEqual([r["sessionId"] for r in rows], ["frueh", "spaet"])
        self.assertEqual([r["sourceFile"] for r in rows],
                         ["2026-W36.json", "2026-W36.json"])
        self.assertEqual([r["sessionId"] for r in august], ["frueh"])

    def test_fehlendes_feld_sessions_wird_gemeldet(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "sessions"
            sub.mkdir()
            (sub / "2026-W36.json").write_text('{"totals": {}}', encoding="utf-8")
            result = sources.load_sessions(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["errors"][0]["code"],
                             "source.week.field_missing")
            self.assertEqual(result["errors"][0]["params"]["field"], "sessions")


class LoadBlocksTests(unittest.TestCase):
    BLOCK = {
        "id": "2026-09-04T13:00:00.000Z",
        "startTime": "2026-09-04T13:00:00.000Z",
        "endTime": "2026-09-04T18:00:00.000Z",
        "actualEndTime": "2026-09-04T17:18:53.931Z",
        "isActive": True,
        "isGap": False,
        "entries": 897,
        "costUSD": 72.70344700000007,
        "totalTokens": 106868524,
        "models": ["claude-opus-5"],
        "tokenCounts": {
            "cacheCreationInputTokens": 4055928,
            "cacheReadInputTokens": 102089149,
            "inputTokens": 1796,
            "outputTokens": 721651,
        },
        "burnRate": {"costPerHour": 16.854133667961634,
                     "tokensPerMinute": 412904.8581868395,
                     "tokensPerMinuteForIndicator": 2795.16147280835},
        "projection": {"remainingMinutes": 41, "totalCost": 84.22,
                       "totalTokens": 123797623},
    }
    GAP = {
        "id": "gap-2026-08-21T02:26:19.934Z",
        "startTime": "2026-08-21T02:26:19.934Z",
        "endTime": "2026-08-21T04:13:42.170Z",
        "actualEndTime": None, "isActive": False, "isGap": True,
        "entries": 0, "costUSD": 0, "totalTokens": 0, "models": [],
        "tokenCounts": {"cacheCreationInputTokens": 0,
                        "cacheReadInputTokens": 0,
                        "inputTokens": 0, "outputTokens": 0},
        "burnRate": None, "projection": None,
    }

    def test_tokencounts_werden_umbenannt(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [self.BLOCK])
            row = sources.load_blocks(Path(tmp))["rows"][0]
            self.assertEqual(row["cacheCreationTokens"], 4055928)
            self.assertEqual(row["cacheReadTokens"], 102089149)
            self.assertEqual(row["outputTokens"], 721651)
            self.assertEqual(row["sumTokens"], row["totalTokens"])

    def test_burnrate_und_projection_flach(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [self.BLOCK])
            row = sources.load_blocks(Path(tmp))["rows"][0]
            self.assertAlmostEqual(row["burnRateCostPerHour"], 16.8541336, places=5)
            self.assertEqual(row["projectionCost"], 84.22)
            self.assertEqual(row["projectionRemainingMinutes"], 41)
            self.assertTrue(row["isActive"])
            self.assertEqual(row["date"], "2026-09-04")

    def test_gap_bleibt_erhalten_aber_markiert(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "blocks", "2026-W36", "blocks",
                       [self.GAP, self.BLOCK])
            rows = sources.load_blocks(Path(tmp))["rows"]
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0]["isGap"])
            self.assertIsNone(rows[0]["burnRateCostPerHour"])

    def test_rows_nach_start_sortiert(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "blocks", "2026-W36", "blocks",
                       [self.BLOCK, self.GAP])
            rows = sources.load_blocks(Path(tmp))["rows"]
            self.assertEqual([r["start"] for r in rows],
                             sorted(r["start"] for r in rows))

    @NEEDS_TZSET
    def test_blockdatum_folgt_der_ortszeit(self):
        """Auch Bloecke werden nach dem Ortszeit-Tag ihres Starts gefiltert."""
        block = dict(self.BLOCK)
        block["id"] = "2026-08-22T23:00:00.000Z"
        block["startTime"] = "2026-08-22T23:00:00.000Z"
        block["endTime"] = "2026-08-23T04:00:00.000Z"
        block["actualEndTime"] = "2026-08-23T01:00:00.000Z"
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [block])
            with fixed_timezone("Europe/Berlin"):
                berlin = sources.load_blocks(Path(tmp))["rows"][0]
            with fixed_timezone("America/Los_Angeles"):
                west = sources.load_blocks(Path(tmp))["rows"][0]
        self.assertEqual(berlin["date"], "2026-08-23")
        self.assertEqual(west["date"], "2026-08-22")
        self.assertEqual(berlin["start"], "2026-08-22T23:00:00.000Z")

    def test_fehlendes_feld_blocks_wird_gemeldet(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "blocks"
            sub.mkdir()
            (sub / "2026-W36.json").write_text("[]", encoding="utf-8")
            result = sources.load_blocks(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["errors"][0]["code"],
                             "source.week.field_missing")
            self.assertEqual(result["errors"][0]["params"]["field"], "blocks")


class LoadRtkTests(unittest.TestCase):
    DAY = {"date": "2026-09-10", "commands": 47, "input_tokens": 44458,
           "output_tokens": 31655, "saved_tokens": 15031,
           "savings_pct": 33.8, "total_time_ms": 193, "avg_time_ms": 4}

    def test_vollstaendige_datei_wird_gelesen(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "rtk", "2026-09", "days", [self.DAY])
            result = sources.load_rtk(Path(tmp))
            self.assertEqual(result["errors"], [])
            self.assertEqual(len(result["rows"]), 1)
            row = result["rows"][0]
            self.assertEqual(row["date"], "2026-09-10")
            self.assertEqual(row["month"], "2026-09")
            self.assertEqual(row["commands"], 47)
            self.assertEqual(row["input_tokens"], 44458)
            self.assertEqual(row["output_tokens"], 31655)
            self.assertEqual(row["saved_tokens"], 15031)
            self.assertEqual(row["savings_pct"], 33.8)
            self.assertEqual(row["total_time_ms"], 193)
            self.assertEqual(row["avg_time_ms"], 4)
            self.assertEqual(row["sourceFile"], "2026-09.json")
            self.assertFalse(result["files"][0]["hasTotals"])

    def test_fehlendes_verzeichnis_liefert_leer(self):
        with TemporaryDirectory() as tmp:
            result = sources.load_rtk(Path(tmp))
            self.assertEqual(result["rows"], [])
            self.assertEqual(result["errors"], [])

    def test_defekte_zeile_landet_in_errors(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "rtk", "2026-09", "days", [
                {"commands": 1, "input_tokens": 1, "output_tokens": 1,
                 "saved_tokens": 0, "savings_pct": 0, "total_time_ms": 1,
                 "avg_time_ms": 1},
                dict(self.DAY),
            ])
            result = sources.load_rtk(Path(tmp))
            self.assertEqual(len(result["rows"]), 1)
            self.assertEqual(len(result["errors"]), 1)
            self.assertIn("2026-09.json", result["errors"][0]["file"])

    def test_mehrere_monatsdateien_werden_zusammengefuehrt(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "rtk", "2026-06", "days", [
                {"date": "2026-06-12", "commands": 1, "input_tokens": 10,
                 "output_tokens": 5, "saved_tokens": 5, "savings_pct": 50.0,
                 "total_time_ms": 10, "avg_time_ms": 10},
            ])
            write_week(Path(tmp), "rtk", "2026-09", "days", [self.DAY])
            rows = sources.load_rtk(Path(tmp))["rows"]
            self.assertEqual([r["date"] for r in rows],
                             ["2026-06-12", "2026-09-10"])

    def test_month_wird_aus_datum_gebildet(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "rtk", "2026-09", "days", [self.DAY])
            row = sources.load_rtk(Path(tmp))["rows"][0]
            self.assertEqual(row["month"], row["date"][:7])


class AgentSplitTests(unittest.TestCase):
    def test_nutzt_agents_feld_wenn_vorhanden(self):
        raw = new_day(
            "2026-09-01",
            [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0),
             breakdown("gpt-5.6-sol", 1, 1, 1, 1, 2.0)],
            agent_rows=[
                ("claude", [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0)]),
                ("codex", [breakdown("gpt-5.6-sol", 1, 1, 1, 1, 2.0)]),
            ],
        )
        day = loader.normalize_day(raw, "2026-09.json")
        split = sources.agent_split([day])
        self.assertEqual(split[0]["source"], "agents")
        self.assertAlmostEqual(split[0]["agents"]["claude"]["cost"], 8.0)
        self.assertAlmostEqual(split[0]["agents"]["codex"]["cost"], 2.0)

    def test_faellt_ohne_agents_feld_auf_heuristik_zurueck(self):
        raw = new_day("2026-08-01",
                      [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0),
                       breakdown("gpt-5.6-sol", 1, 1, 1, 1, 2.0)])
        day = loader.normalize_day(raw, "2026-08.json")
        split = sources.agent_split([day])
        self.assertEqual(split[0]["source"], "heuristik")
        self.assertAlmostEqual(split[0]["agents"]["codex"]["cost"], 2.0)
        self.assertEqual(split[0]["agents"]["codex"]["tokens"], 4)

    def test_prefer_agents_false_erzwingt_heuristik(self):
        raw = new_day(
            "2026-09-01",
            [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0),
             breakdown("gpt-5.6-sol", 1, 1, 1, 1, 2.0)],
            agent_rows=[("claude", [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0)]),
                        ("codex", [breakdown("gpt-5.6-sol", 1, 1, 1, 1, 2.0)])],
        )
        day = loader.normalize_day(raw, "2026-09.json")
        split = sources.agent_split([day], prefer_agents=False)
        self.assertEqual(split[0]["source"], "heuristik")
        self.assertAlmostEqual(split[0]["agents"]["codex"]["cost"], 2.0)

    def test_unbekannter_agentname_wird_uebernommen(self):
        raw = new_day("2026-09-02", [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0)],
                      agent_rows=[("gemini",
                                   [breakdown("claude-opus-5", 1, 2, 3, 4, 8.0)])])
        day = loader.normalize_day(raw, "2026-09.json")
        split = sources.agent_split([day])
        self.assertIn("gemini", split[0]["agents"])


class CheckExtrasTests(unittest.TestCase):
    def _dir_with_matching_data(self, tmp):
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
        write_projects(Path(tmp), "2026-09", {
            "-a-b": [project_day("2026-09-01", "-a-b", bd)],
        })
        return Path(tmp)

    def test_stimmige_daten_erzeugen_keine_meldung(self):
        with TemporaryDirectory() as tmp:
            extras = sources.load_extras(self._dir_with_matching_data(tmp))
            result = sources.check_extras(extras, [])
            self.assertEqual(result["issues"], [])
            self.assertEqual(result["checks"]["projectFiles"], 1)

    def test_abweichende_totals_werden_gemeldet(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09",
                           {"-a-b": [project_day("2026-09-01", "-a-b", bd)]},
                           totals={"inputTokens": 999, "outputTokens": 2,
                                   "cacheCreationTokens": 3, "cacheReadTokens": 4,
                                   "totalTokens": 10, "totalCost": 5.0})
            extras = sources.load_extras(Path(tmp))
            issues = sources.check_extras(extras, [])["issues"]
            self.assertTrue(any(i["scope"] == "projects" for i in issues))

    def test_projektmeldungen_nennen_konkrete_zahlen(self):
        """Jede Meldung soll nachvollziehbar sein, ohne die Datei zu oeffnen."""
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09",
                           {"-a-b": [project_day("2026-09-01", "-a-b", bd)]},
                           totals={"inputTokens": 999, "outputTokens": 2,
                                   "cacheCreationTokens": 3, "cacheReadTokens": 4,
                                   "totalTokens": 1008, "totalCost": 5.0})
            issues = sources.check_extras(sources.load_extras(Path(tmp)), [])["issues"]
        codes = [i["code"] for i in issues if i["scope"] == "projects"]
        tokensumme = next(i for i in issues if i["scope"] == "projects"
                          and i["code"] == "check.projects.token_mismatch")
        self.assertEqual(tokensumme["params"]["summed"], 10)
        self.assertEqual(tokensumme["params"]["total"], 1008)
        feld = next(i for i in issues if i["scope"] == "projects"
                    and i["code"] == "check.projects.field_mismatch"
                    and i["params"]["field"] == "inputTokens")
        self.assertEqual(feld["params"]["summed"], 1)
        self.assertEqual(feld["params"]["total"], 999)
        self.assertIn("check.projects.token_mismatch", codes)
        self.assertIn("check.projects.field_mismatch", codes)

    def test_block_tokencounts_abweichung_wird_gemeldet(self):
        with TemporaryDirectory() as tmp:
            block = dict(LoadBlocksTests.BLOCK)
            block["totalTokens"] = 42
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [block])
            extras = sources.load_extras(Path(tmp))
            issues = sources.check_extras(extras, [])["issues"]
            self.assertTrue(any(i["scope"] == "block" for i in issues))

    def test_kreuzpruefung_projekte_gegen_monatsdatei(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09",
                           {"-a-b": [project_day("2026-09-01", "-a-b", bd)]})
            other = [breakdown("claude-opus-5", 1, 2, 3, 4, 99.0)]
            days = [loader.normalize_day(new_day("2026-09-01", other), "2026-09.json")]
            extras = sources.load_extras(Path(tmp))
            issues = sources.check_extras(extras, days)["issues"]
            self.assertTrue(any(i["scope"] == "kreuzpruefung" for i in issues))

    def test_kreuzpruefung_vergleicht_projekte_nur_mit_claude(self):
        with TemporaryDirectory() as tmp:
            claude = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            codex = [breakdown("gpt-5.6-sol", 1, 2, 3, 4, 2.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [project_day("2026-09-01", "-a-b", claude)],
            })
            raw = new_day(
                "2026-09-01", claude + codex,
                agents=("claude", "codex"),
                agent_rows=[("claude", claude), ("codex", codex)],
            )
            days = [loader.normalize_day(raw, "2026-09.json")]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        self.assertEqual(
            [i for i in issues if i["scope"] == "kreuzpruefung"], [],
        )

    def test_kreuzpruefung_nutzt_modellheuristik_und_nennt_nur_abweichende_tage(self):
        with TemporaryDirectory() as tmp:
            claude_five = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            claude_nine = [breakdown("claude-opus-5", 1, 2, 3, 4, 9.0)]
            codex = [breakdown("gpt-5.6-sol", 1, 2, 3, 4, 2.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [
                    project_day("2026-09-01", "-a-b", claude_five),
                    project_day("2026-09-02", "-a-b", claude_five),
                ],
            })
            days = [
                loader.normalize_day(
                    new_day("2026-09-01", claude_five + codex),
                    "2026-09.json",
                ),
                loader.normalize_day(
                    new_day("2026-09-02", claude_nine), "2026-09.json",
                ),
            ]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        mismatch = [
            i for i in issues if i["code"] == "check.crosscheck.cost_mismatch"
        ]
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0]["params"], {
            "projectSum": 5.0,
            "monthlySum": 9.0,
            "dates": ["2026-09-02"],
        })

    def test_kreuzpruefung_meldet_im_projektarchiv_fehlende_tage(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [project_day("2026-09-02", "-a-b", bd)],
            })
            days = [
                loader.normalize_day(new_day("2026-09-01", bd), "2026-09.json"),
                loader.normalize_day(new_day("2026-09-02", bd), "2026-09.json"),
            ]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        missing = [
            i for i in issues
            if i["code"] == "check.crosscheck.projects_days_missing"
        ]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["params"]["dates"], ["2026-09-01"])
        self.assertFalse(any(
            i["code"] == "check.crosscheck.cost_mismatch" for i in issues
        ))

    def test_kreuzpruefung_erkennt_leere_projektdatei_als_abdeckungsluecke(self):
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-09", {})
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            days = [
                loader.normalize_day(new_day("2026-09-01", bd), "2026-09.json"),
            ]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        missing = [
            i for i in issues
            if i["code"] == "check.crosscheck.projects_days_missing"
        ]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["params"]["dates"], ["2026-09-01"])

    def test_kreuzpruefung_meldet_in_monatsdatei_fehlende_tage(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [
                    project_day("2026-09-01", "-a-b", bd),
                    project_day("2026-09-02", "-a-b", bd),
                ],
            })
            days = [
                loader.normalize_day(new_day("2026-09-02", bd), "2026-09.json"),
            ]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        missing = [
            i for i in issues
            if i["code"] == "check.crosscheck.monthly_days_missing"
        ]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["params"]["dates"], ["2026-09-01"])

    def test_kreuzpruefung_wird_ohne_aufteilbare_monatskosten_sichtbar_uebersprungen(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [project_day("2026-09-01", "-a-b", bd)],
            })
            raw = new_day("2026-09-01", [])
            raw["totalCost"] = 5.0
            days = [loader.normalize_day(raw, "2026-09.json")]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        crosscheck = [i for i in issues if i["scope"] == "kreuzpruefung"]
        self.assertEqual(len(crosscheck), 1)
        self.assertEqual(crosscheck[0]["level"], "info")
        self.assertEqual(crosscheck[0]["code"], "check.crosscheck.skipped")

    def test_kreuzpruefung_ueberspringt_unvollstaendige_agentenaufteilung(self):
        with TemporaryDirectory() as tmp:
            claude = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [project_day("2026-09-01", "-a-b", claude)],
            })
            raw = new_day(
                "2026-09-01", claude,
                agent_rows=[("claude", claude)],
            )
            raw["totalCost"] = 10.0
            days = [loader.normalize_day(raw, "2026-09.json")]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        crosscheck = [i for i in issues if i["scope"] == "kreuzpruefung"]
        self.assertEqual(len(crosscheck), 1)
        self.assertEqual(crosscheck[0]["level"], "info")
        self.assertEqual(crosscheck[0]["code"], "check.crosscheck.skipped")

    def test_kreuzpruefung_verwechselt_kleine_kosten_nicht_mit_fehlendem_tag(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-haiku-4-5", 1, 2, 3, 4, 0.005)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [project_day("2026-09-01", "-a-b", bd)],
            })
            days = [
                loader.normalize_day(new_day("2026-09-01", bd), "2026-09.json"),
            ]
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), days,
            )["issues"]
        self.assertEqual(
            [i for i in issues if i["scope"] == "kreuzpruefung"], [],
        )

    def test_sessiondatei_wird_vor_wochenuebergreifendem_deduplizieren_geprueft(self):
        """A later copy of a session does not invalidate the older file."""
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
            write_week(Path(tmp), "sessions", "2026-W35", "sessions", [
                _session("s1", "-a-b", "2026-08-20T00:00:00.000Z",
                         "2026-08-20T01:00:00.000Z", 1.0, bd),
            ], totals={"totalCost": 1.0})
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-08-20T00:00:00.000Z",
                         "2026-08-20T02:00:00.000Z", 9.0, bd),
            ], totals={"totalCost": 9.0})
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), [],
            )["issues"]
        self.assertEqual([i for i in issues if i["scope"] == "sessions"], [])

    def test_sessiondatei_mit_falschen_totals_bleibt_ein_befund(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-08-20T00:00:00.000Z",
                         "2026-08-20T01:00:00.000Z", 1.0, bd),
            ], totals={"totalCost": 9.0})
            issues = sources.check_extras(
                sources.load_extras(Path(tmp)), [],
            )["issues"]
        session_issues = [i for i in issues if i["scope"] == "sessions"]
        self.assertEqual(len(session_issues), 1)
        self.assertEqual(session_issues[0]["code"],
                         "check.sessions.cost_mismatch")
        self.assertEqual(session_issues[0]["params"], {
            "summed": 1.0, "total": 9.0,
        })

    def test_bloecke_gegen_sessions(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [{
                "sessionId": "s1", "projectPath": "-a-b",
                "firstActivity": "2026-09-01T10:00:00.000Z",
                "lastActivity": "2026-09-01T11:00:00.000Z",
                "inputTokens": 1, "outputTokens": 2, "cacheCreationTokens": 3,
                "cacheReadTokens": 4, "totalTokens": 10, "totalCost": 5.0,
                "modelsUsed": ["claude-opus-5"], "modelBreakdowns": bd,
            }])
            block = dict(LoadBlocksTests.BLOCK)
            block["costUSD"] = 99.0
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [block])
            extras = sources.load_extras(Path(tmp))
            issues = sources.check_extras(extras, [])["issues"]
            self.assertTrue(any(i["scope"] == "wochenlauf" for i in issues))

    def test_gegenprobe_wird_bei_gleicher_wochenabdeckung_ausgefuehrt(self):
        """Deckungsgleiche Wochen: es wird verglichen, nicht uebersprungen."""
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-09-01T10:00:00.000Z",
                         "2026-09-01T11:00:00.000Z", 5.0, bd)])
            block = dict(LoadBlocksTests.BLOCK)
            block["costUSD"] = 5.0
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [block])
            result = sources.check_extras(sources.load_extras(Path(tmp)), [])
        self.assertEqual([i for i in result["issues"]
                          if i["scope"] == "wochenlauf"], [])
        self.assertEqual(result["checks"]["weekFilesCompared"],
                         ["2026-W36.json"])

    def test_fehlende_sessiondatei_meldet_die_uebersprungene_gegenprobe(self):
        """Bricht der weekly-Lauf nach den Bloecken ab, faellt die Gegenprobe aus.

        Der Ausstieg war bisher still: der Statusbereich blieb gruen und der
        Nutzer glaubte, gegengeprueft worden zu sein. Die Meldung der Stufe
        info benennt jetzt, dass und warum uebersprungen wurde.
        """
        with TemporaryDirectory() as tmp:
            block = dict(LoadBlocksTests.BLOCK)
            write_week(Path(tmp), "blocks", "2026-W37", "blocks", [block])
            issues = sources.check_extras(sources.load_extras(Path(tmp)), [])["issues"]
        gemeldet = [i for i in issues if i["scope"] == "wochenlauf"]
        self.assertEqual(len(gemeldet), 1)
        self.assertEqual(gemeldet[0]["level"], "info")
        self.assertEqual(gemeldet[0]["code"], "check.weekrun.skipped")
        self.assertEqual(gemeldet[0]["params"]["missingSessions"],
                         ["2026-W37.json"])
        self.assertEqual(gemeldet[0]["params"]["missingBlocks"], [])

    def test_fehlende_blockdatei_meldet_die_uebersprungene_gegenprobe(self):
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-09-01T10:00:00.000Z",
                         "2026-09-01T11:00:00.000Z", 5.0, bd)])
            block = dict(LoadBlocksTests.BLOCK)
            write_week(Path(tmp), "blocks", "2026-W37", "blocks", [block])
            issues = sources.check_extras(sources.load_extras(Path(tmp)), [])["issues"]
        gemeldet = [i for i in issues if i["scope"] == "wochenlauf"]
        self.assertEqual(len(gemeldet), 1)
        self.assertEqual(gemeldet[0]["level"], "info")
        self.assertEqual(gemeldet[0]["code"], "check.weekrun.skipped")
        self.assertTrue(gemeldet[0]["params"]["missingBlocks"])
        self.assertTrue(gemeldet[0]["params"]["missingSessions"])

    def test_ohne_blockdateien_gibt_es_nichts_zu_ueberspringen(self):
        bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("s1", "-a-b", "2026-09-01T10:00:00.000Z",
                         "2026-09-01T11:00:00.000Z", 5.0, bd)])
            issues = sources.check_extras(sources.load_extras(Path(tmp)), [])["issues"]
        self.assertEqual([i for i in issues if i["scope"] == "wochenlauf"], [])

    def test_agents_summe_abweichung_wird_gemeldet(self):
        raw = new_day("2026-09-01", [breakdown("claude-opus-5", 1, 2, 3, 4, 10.0)],
                      agent_rows=[("claude",
                                   [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)])])
        day = loader.normalize_day(raw, "2026-09.json")
        empty = {"projects": {"rows": [], "files": [], "errors": []},
                 "sessions": {"rows": [], "files": [], "errors": []},
                 "blocks": {"rows": [], "files": [], "errors": []},
                 "rtk": {"rows": [], "files": [], "errors": []},
                 "errors": []}
        issues = sources.check_extras(empty, [day])["issues"]
        self.assertTrue(any(i["scope"] == "agents" for i in issues))

    def test_rtk_datum_passt_nicht_zum_dateinamen(self):
        with TemporaryDirectory() as tmp:
            write_week(Path(tmp), "rtk", "2026-09", "days", [
                {"date": "2026-08-31", "commands": 1, "input_tokens": 10,
                 "output_tokens": 5, "saved_tokens": 5, "savings_pct": 50.0,
                 "total_time_ms": 10, "avg_time_ms": 10},
            ])
            extras = sources.load_extras(Path(tmp))
            result = sources.check_extras(extras, [])
            self.assertTrue(any(i["scope"] == "rtk" for i in result["issues"]))
            self.assertEqual(result["checks"]["rtkFiles"], 1)
            self.assertEqual(result["checks"]["rtkRows"], 1)
            self.assertEqual(result["checks"]["rtkDays"], 1)

    def test_rtk_datum_mehrfach_in_verschiedenen_dateien(self):
        with TemporaryDirectory() as tmp:
            day = {"date": "2026-09-10", "commands": 1, "input_tokens": 10,
                   "output_tokens": 5, "saved_tokens": 5, "savings_pct": 50.0,
                   "total_time_ms": 10, "avg_time_ms": 10}
            write_week(Path(tmp), "rtk", "2026-09", "days", [day])
            write_week(Path(tmp), "rtk", "2026-10", "days", [dict(day)])
            extras = sources.load_extras(Path(tmp))
            issues = sources.check_extras(extras, [])["issues"]
            duplicate = [i for i in issues
                         if i["code"] == "check.rtk.duplicate_date"]
            self.assertEqual(duplicate[0]["params"]["files"],
                             ["2026-09.json", "2026-10.json"])


class ProjectEdgeTests(unittest.TestCase):
    def test_project_value_that_is_no_list_is_reported(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09", {
                "-a-b": {"date": "2026-09-01"},
                "-a-c": [project_day("2026-09-01", "-a-c", bd)],
            }, totals={})
            result = sources.load_projects(Path(tmp))
        self.assertEqual([r["project"] for r in result["rows"]], ["-a-c"])
        self.assertEqual(result["errors"], [{
            "file": "2026-09.json",
            "code": "source.projects.entry_not_an_array",
            "params": {"file": "2026-09.json", "project": "-a-b"},
        }])

    def test_impossible_date_is_reported(self):
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [{"date": "2026-02-30", "totalCost": 1.0}],
            }, totals={})
            result = sources.load_projects(Path(tmp))
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["errors"][0]["code"], "source.projects.bad_date")
        self.assertEqual(result["errors"][0]["params"]["index"], 0)

    def test_entry_without_breakdowns_has_empty_model_lists(self):
        with TemporaryDirectory() as tmp:
            write_projects(Path(tmp), "2026-09", {
                "-a-b": [{"date": "2026-09-01", "totalCost": 1.0,
                          "modelBreakdowns": None}],
            }, totals={})
            row = sources.load_projects(Path(tmp))["rows"][0]
        self.assertEqual(row["modelBreakdowns"], [])
        self.assertEqual(row["modelsUsed"], [])
        self.assertEqual(row["totalCost"], 1.0)

    def test_models_used_falls_back_to_breakdown_names(self):
        with TemporaryDirectory() as tmp:
            day = project_day("2026-09-01", "-a-b",
                              [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)])
            del day["modelsUsed"]
            write_projects(Path(tmp), "2026-09", {"-a-b": [day]})
            row = sources.load_projects(Path(tmp))["rows"][0]
        self.assertEqual(row["modelsUsed"], ["claude-opus-5"])


class SessionEdgeTests(unittest.TestCase):
    def test_invalid_first_activity_is_reported(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                _session("kaputt", "-a-b", "gestern", "2026-09-01T10:00:00Z", 1.0, bd),
                _session("ohne-id", "-a-b", "2026-09-01T09:00:00Z",
                         "2026-09-01T10:00:00Z", 1.0, bd) | {"sessionId": ""},
                _session("gut", "-a-b", "2026-09-01T09:00:00Z",
                         "2026-09-01T10:00:00Z", 1.0, bd),
            ])
            result = sources.load_sessions(Path(tmp))
        self.assertEqual([r["sessionId"] for r in result["rows"]], ["gut"])
        self.assertEqual(
            [(e["code"], e["params"]["index"]) for e in result["errors"]],
            [("source.sessions.bad_entry", 0), ("source.sessions.bad_entry", 1)])
        self.assertEqual(result["files"][0]["rows"], 1)

    def test_non_object_entry_is_reported_and_not_a_row(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 1.0)]
            write_week(Path(tmp), "sessions", "2026-W36", "sessions", [
                "keine-session",
                _session("gut", "-a-b", "2026-09-01T09:00:00Z",
                         "2026-09-01T10:00:00Z", 1.0, bd),
            ])
            result = sources.load_sessions(Path(tmp))
        self.assertEqual([r["sessionId"] for r in result["rows"]], ["gut"])
        self.assertEqual(result["errors"], [{
            "file": "2026-W36.json",
            "code": "source.sessions.entry_not_an_object",
            "params": {"file": "2026-W36.json", "index": 0},
        }])
        self.assertEqual(result["files"][0]["rows"], 1)

    def test_broken_week_file_is_reported_and_not_accepted(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "sessions"
            sub.mkdir()
            (sub / "2026-W36.json").write_text("{kein json", encoding="utf-8")
            result = sources.load_sessions(Path(tmp))
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["errors"][0]["code"], sources.SOURCE_FILE_UNREADABLE)
        self.assertFalse(result["files"][0]["accepted"])


class BlockEdgeTests(unittest.TestCase):
    def test_block_without_start_or_id_is_reported(self):
        with TemporaryDirectory() as tmp:
            no_start = dict(LoadBlocksTests.BLOCK, startTime=None)
            no_id = dict(LoadBlocksTests.BLOCK, id="")
            write_week(Path(tmp), "blocks", "2026-W36", "blocks",
                       [no_start, no_id, "kein-block", LoadBlocksTests.BLOCK])
            result = sources.load_blocks(Path(tmp))
        self.assertEqual([r["id"] for r in result["rows"]],
                         [LoadBlocksTests.BLOCK["id"]])
        self.assertEqual(
            [(e["code"], e["params"]["index"]) for e in result["errors"]],
            [("source.blocks.bad_entry", 0), ("source.blocks.bad_entry", 1),
             ("source.blocks.entry_not_an_object", 2)])
        self.assertEqual(result["errors"][2]["params"],
                         {"file": "2026-W36.json", "index": 2})

    def test_missing_token_counts_and_end_give_zero_and_no_duration(self):
        with TemporaryDirectory() as tmp:
            block = dict(LoadBlocksTests.BLOCK, tokenCounts="x",
                         endTime=None, actualEndTime=None)
            write_week(Path(tmp), "blocks", "2026-W36", "blocks", [block])
            row = sources.load_blocks(Path(tmp))["rows"][0]
        self.assertEqual(row["sumTokens"], 0)
        self.assertIsNone(row["end"])
        self.assertIsNone(row["durationMinutes"])


class RtkEdgeTests(unittest.TestCase):
    def test_broken_file_is_reported(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "rtk"
            sub.mkdir()
            (sub / "2026-09.json").write_text("{kein json", encoding="utf-8")
            result = sources.load_rtk(Path(tmp))
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["errors"][0]["code"], sources.SOURCE_FILE_UNREADABLE)
        self.assertFalse(result["files"][0]["accepted"])

    def test_file_without_days_is_reported(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "rtk"
            sub.mkdir()
            (sub / "2026-09.json").write_text('{"days": {}}', encoding="utf-8")
            result = sources.load_rtk(Path(tmp))
        self.assertEqual(result["errors"], [{
            "file": "2026-09.json", "code": "source.rtk.days_missing",
            "params": {"file": "2026-09.json"},
        }])
        self.assertFalse(result["files"][0]["accepted"])


def _status_record(job="daily", **overrides):
    record = {"schema": 1, "job": job,
              "startedAt": "2026-09-01T10:00:00Z",
              "finishedAt": "2026-09-01T10:01:00Z",
              "exitCode": 0, "targets": []}
    record.update(overrides)
    return record


class StatusEdgeTests(unittest.TestCase):
    def test_calendar_impossible_timestamp_is_rejected(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "status"
            sub.mkdir()
            record = _status_record(finishedAt="2026-02-30T10:00:00Z")
            (sub / "daily.last.json").write_text(json.dumps(record), encoding="utf-8")
            result = sources.load_status(Path(tmp))
        self.assertIsNone(result["jobs"]["daily"]["last"])
        self.assertEqual(result["errors"], [{
            "file": "daily.last.json",
            "code": "source.status.bad_file.timestamp",
            "params": {"file": "daily.last.json", "field": "finishedAt"},
        }])

    def test_unreadable_status_file_is_reported(self):
        with TemporaryDirectory() as tmp:
            sub = Path(tmp) / "status"
            sub.mkdir()
            (sub / "daily.ok.json").write_text(
                json.dumps(_status_record()), encoding="utf-8")
            with mock.patch.object(Path, "read_bytes",
                                   side_effect=PermissionError("verweigert")):
                result = sources.load_status(Path(tmp))
        self.assertIsNone(result["jobs"]["daily"]["ok"])
        self.assertEqual(result["errors"], [{
            "file": "daily.ok.json", "code": sources.SOURCE_FILE_UNREADABLE,
            "params": {"file": "daily.ok.json", "reason": "verweigert"},
        }])


class ClaudeCostTests(unittest.TestCase):
    def _day(self, breakdowns, total_cost):
        raw = new_day("2026-09-01", breakdowns)
        raw["totalCost"] = total_cost
        return loader.normalize_day(raw, "2026-09.json")

    def test_breakdowns_that_do_not_add_up_give_no_claude_cost(self):
        day = self._day([breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)], 9.0)
        self.assertIsNone(sources._claude_cost(day))

    def test_inconsistent_breakdowns_skip_the_crosscheck_visibly(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09",
                           {"-a-b": [project_day("2026-09-01", "-a-b", bd)]})
            extras = sources.load_extras(Path(tmp))
        issues = sources.check_extras(extras, [self._day(bd, 9.0)])["issues"]
        skipped = [i for i in issues if i["code"] == "check.crosscheck.skipped"]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["level"], "info")

    def test_day_without_any_breakdown_is_undecided(self):
        day = self._day([], 0.0)
        self.assertIsNone(sources._has_claude_breakdown(day))
        self.assertIsNone(sources._claude_cost(day))


class ProjectFileCostTests(unittest.TestCase):
    def test_cost_mismatch_against_totals_is_reported_with_raw_values(self):
        with TemporaryDirectory() as tmp:
            bd = [breakdown("claude-opus-5", 1, 2, 3, 4, 5.0)]
            write_projects(Path(tmp), "2026-09",
                           {"-a-b": [project_day("2026-09-01", "-a-b", bd)]},
                           totals={"inputTokens": 1, "outputTokens": 2,
                                   "cacheCreationTokens": 3, "cacheReadTokens": 4,
                                   "totalTokens": 10, "totalCost": 7.5})
            issues = sources.check_extras(sources.load_extras(Path(tmp)), [])["issues"]
        mismatch = [i for i in issues if i["code"] == "check.projects.cost_mismatch"]
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0]["key"], "2026-09.json")
        self.assertEqual(mismatch[0]["params"], {"summed": 5.0, "total": 7.5})


class AnnotationTests(unittest.TestCase):
    def test_annotations_of_all_functions_resolve(self):
        # Annotations are evaluated lazily; a stale name would only fail when
        # someone introspects the function, so resolve them all here once.
        for name, func in inspect.getmembers(sources, inspect.isfunction):
            if func.__module__ == sources.__name__:
                with self.subTest(function=name):
                    typing.get_type_hints(func)


if __name__ == "__main__":
    unittest.main()
