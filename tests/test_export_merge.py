"""Tests for export/ccusage-merge.py, mainly the per-day mode --keep-larger."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import BASE_DIR

SCRIPT = BASE_DIR / "export" / "ccusage-merge.py"
UNCHANGED = 4


def day(period, cost, tokens=100, **extra):
    return {"period": period, "totalCost": cost, "totalTokens": tokens, **extra}


def project_day(date, cost, tokens=100):
    return {"date": date, "totalCost": cost, "totalTokens": tokens}


class KeepLargerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.new = self.root / "new.json"
        self.old = self.root / "old.json"
        self.out = self.root / "out.json"

    def merge(self, new, old, *flags):
        self.new.write_text(json.dumps(new), encoding="utf-8")
        if old is not None:
            self.old.write_text(json.dumps(old), encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), *flags,
                               str(self.new), str(self.old), str(self.out)],
                              capture_output=True, text=True)

    def result(self):
        return json.loads(self.out.read_text(encoding="utf-8"))

    def test_new_day_is_added_and_larger_archive_days_stay(self):
        # The case from 2026-10: older JSONL files are gone, so the export is
        # smaller for the first days but is the only source of the last day.
        old = {"daily": [day("2026-10-01", 50.0), day("2026-10-30", 10.0)],
               "totals": {"totalCost": 60.0, "totalTokens": 200}}
        new = {"daily": [day("2026-10-01", 20.0), day("2026-10-30", 10.0),
                         day("2026-10-31", 5.0)],
               "totals": {"totalCost": 35.0, "totalTokens": 300}}
        proc = self.merge(new, old, "--keep-larger")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        merged = self.result()
        self.assertEqual([(d["period"], d["totalCost"]) for d in merged["daily"]],
                         [("2026-10-01", 50.0), ("2026-10-30", 10.0), ("2026-10-31", 5.0)])
        self.assertEqual(merged["totals"]["totalCost"], 65.0)
        self.assertEqual(merged["totals"]["totalTokens"], 300)

    def test_larger_export_day_replaces_the_archive_day(self):
        old = {"daily": [day("2026-10-31", 1.0, tokens=10)]}
        new = {"daily": [day("2026-10-31", 4.0, tokens=40)]}
        proc = self.merge(new, old, "--keep-larger")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.result()["daily"][0]["totalCost"], 4.0)

    def test_nothing_gained_exits_unchanged_and_writes_nothing(self):
        old = {"daily": [day("2026-10-01", 50.0), day("2026-10-02", 3.0)]}
        new = {"daily": [day("2026-10-01", 20.0), day("2026-10-02", 3.0)]}
        proc = self.merge(new, old, "--keep-larger")
        self.assertEqual(proc.returncode, UNCHANGED, proc.stderr)
        self.assertFalse(self.out.exists())

    def test_date_field_is_accepted_as_day_key(self):
        old = {"daily": [{"date": "2026-10-01", "totalCost": 5}]}
        new = {"daily": [{"date": "2026-10-01", "totalCost": 1},
                         {"date": "2026-10-02", "totalCost": 1}]}
        proc = self.merge(new, old, "--keep-larger")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([d["totalCost"] for d in self.result()["daily"]], [5, 1])

    def test_projects_are_merged_per_project_and_day(self):
        old = {"projects": {"a": [project_day("2026-10-01", 9.0)],
                            "gone": [project_day("2026-10-02", 2.0)]},
               "totals": {"totalCost": 11.0}}
        new = {"projects": {"a": [project_day("2026-10-01", 4.0),
                                  project_day("2026-10-31", 1.0)],
                            "b": [project_day("2026-10-31", 3.0)]},
               "totals": {"totalCost": 8.0}}
        proc = self.merge(new, old, "--keep-larger")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        merged = self.result()
        projects = {name: [(r["date"], r["totalCost"]) for r in rows]
                    for name, rows in merged["projects"].items()}
        self.assertEqual(projects, {
            "a": [("2026-10-01", 9.0), ("2026-10-31", 1.0)],
            "b": [("2026-10-31", 3.0)],
            "gone": [("2026-10-02", 2.0)],
        })
        self.assertEqual(merged["totals"]["totalCost"], 15.0)

    def test_missing_archive_takes_the_export(self):
        new = {"daily": [day("2026-10-31", 5.0)]}
        proc = self.merge(new, None, "--keep-larger")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.result()["daily"], new["daily"])

    def test_default_mode_still_lets_the_export_win(self):
        old = {"blocks": [{"id": "b1", "totalCost": 9}, {"id": "old", "totalCost": 2}]}
        new = {"blocks": [{"id": "b1", "totalCost": 1}]}
        proc = self.merge(new, old)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        costs = {b["id"]: b["totalCost"] for b in self.result()["blocks"]}
        self.assertEqual(costs, {"b1": 1, "old": 2})


if __name__ == "__main__":
    unittest.main()
