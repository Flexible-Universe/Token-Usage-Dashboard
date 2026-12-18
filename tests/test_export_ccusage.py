"""Tests for export/ccusage-export.py, run with a stub ccusage."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests.helpers import BASE_DIR, coverage_env, make_stub, minimal_path

SCRIPT = BASE_DIR / "export" / "ccusage-export.py"

# Answers depend on the arguments, because ccusage-check.py rejects an export
# without records and the script would otherwise abort before "ok". Every
# call is appended to calls.log next to the stub. STUB_EMPTY lists argument
# values (comma separated) whose calls answer with an export without records.
STUB = """import os, sys
from pathlib import Path
args = " ".join(sys.argv[1:])
with open(Path(__file__).with_name("calls.log"), "a", encoding="utf-8") as fh:
    fh.write(args + "\\n")
if os.environ.get("STUB_FAIL"):
    sys.exit(1)
empty = os.environ.get("STUB_EMPTY")
if empty and any(word in empty.split(",") for word in sys.argv[1:]):
    # What ccusage prints for a range without usage: valid JSON, no records.
    print('{"daily": [], "projects": {}, "totals": {"totalCost": 0}}')
    sys.exit(0)
if args.startswith("claude daily"):
    print('{"projects": {"p": [{"date": "2026-10-01", "totalCost": 1}]}}')
elif args.startswith("claude session"):
    print('{"sessions": [{"sessionId": "s1", "totalCost": 1}]}')
elif args.startswith("blocks"):
    print('{"blocks": [{"id": "b1", "totalCost": 1}]}')
elif args.startswith("daily"):
    print('{"daily": [{"date": "2026-10-01", "totalCost": 1}]}')
else:
    sys.exit(1)
"""


def scheduler_env(root: Path, **extra) -> dict:
    """The sparse environment of a scheduler, plus what the test sets."""
    env = {"PATH": minimal_path(), "HOME": str(root), "USERPROFILE": str(root),
           "CCUSAGE_SEARCH_DIRS": "", "RTK_SEARCH_DIRS": ""}
    if os.name == "nt":
        env["SystemRoot"] = os.environ.get("SystemRoot", r"C:\Windows")
    env.update(coverage_env())
    env.update(extra)
    return env


class CcusageExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.status = self.data / "status"
        self.stub = make_stub(self.root / "stubbin", "ccusage", STUB)

    def run_script(self, *args, ccusage_bin=None, **extra_env):
        env = scheduler_env(self.root, CCUSAGE_DATA_DIR=str(self.data),
                            CCUSAGE_BIN=str(ccusage_bin or self.stub), **extra_env)
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                              capture_output=True, text=True)

    def read(self, name):
        return json.loads((self.status / name).read_text(encoding="utf-8"))

    def test_daily_success_writes_last_and_ok(self):
        result = self.run_script("daily")
        self.assertEqual(result.returncode, 0, result.stderr)
        last = self.read("daily.last.json")
        self.assertEqual(last, self.read("daily.ok.json"))
        self.assertEqual(last["job"], "daily")
        self.assertEqual(last["exitCode"], 0)
        self.assertTrue(last["targets"])
        for entry in last["targets"]:
            self.assertIn(entry["result"], ("ok", "frozen"))
        month = date.today().strftime("%Y-%m")
        files = [entry["file"] for entry in last["targets"]]
        # Names are relative to the data directory, never prefixed with its name.
        self.assertIn(f"{month}.json", files)
        self.assertIn(f"projects/{month}.json", files)
        self.assertTrue((self.data / f"{month}.json").is_file())
        self.assertIn("OK", (self.data / "logs" / "daily.log").read_text(encoding="utf-8"))

    def test_daily_failure_writes_only_last(self):
        result = self.run_script("daily", STUB_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.status / "daily.ok.json").exists())
        last = self.read("daily.last.json")
        self.assertEqual(last["exitCode"], result.returncode)
        self.assertTrue(last["targets"])
        for entry in last["targets"]:
            self.assertEqual(entry["result"], "failed")

    def test_weekly_records_lookback_days(self):
        result = self.run_script("weekly", CCUSAGE_LOOKBACK_DAYS="9")
        self.assertEqual(result.returncode, 0, result.stderr)
        last = self.read("weekly.last.json")
        self.assertEqual(last["lookbackDays"], 9)
        files = sorted(entry["file"] for entry in last["targets"])
        self.assertEqual(len(files), 2)
        self.assertRegex(files[0], r"^blocks/\d{4}-W\d{2}\.json$")
        self.assertRegex(files[1], r"^sessions/\d{4}-W\d{2}\.json$")
        self.assertTrue((self.status / "weekly.ok.json").exists())

    def test_options_replace_the_environment_variables(self):
        # cmd.exe and PowerShell cannot prefix a command with variables, so
        # the dashboard's remedy command uses the options.
        other = self.root / "other"
        env = scheduler_env(self.root, CCUSAGE_BIN=str(self.stub))
        result = subprocess.run([sys.executable, str(SCRIPT), "weekly",
                                 "--data-dir", str(other), "--lookback-days", "33"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        last = json.loads((other / "status" / "weekly.last.json").read_text(encoding="utf-8"))
        self.assertEqual(last["lookbackDays"], 33)

    def test_weekly_merges_into_existing_file(self):
        self.assertEqual(self.run_script("weekly").returncode, 0)
        blocks = next((self.data / "blocks").glob("*.json"))
        payload = json.loads(blocks.read_text(encoding="utf-8"))
        payload["blocks"].append({"id": "old", "totalCost": 2})
        blocks.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(self.run_script("weekly").returncode, 0)
        ids = {b["id"] for b in json.loads(blocks.read_text(encoding="utf-8"))["blocks"]}
        self.assertEqual(ids, {"b1", "old"})

    def test_strict_regression_keeps_the_existing_file(self):
        month = date.today().strftime("%Y-%m")
        target = self.data / f"{month}.json"
        target.parent.mkdir(parents=True)
        bigger = {"daily": [{"date": f"{month}-0{i}", "totalCost": 5} for i in range(1, 4)]}
        target.write_text(json.dumps(bigger), encoding="utf-8")
        result = self.run_script("daily")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), bigger)
        results = {e["file"]: e["result"] for e in self.read("daily.last.json")["targets"]}
        self.assertEqual(results[f"{month}.json"], "aborted")

    def test_monthly_regression_counts_as_frozen(self):
        prev = date.today().replace(day=1) - timedelta(days=1)
        target = self.data / f"{prev:%Y-%m}.json"
        target.parent.mkdir(parents=True)
        # The archive must hold the stub's fixed day with more usage, or the
        # export adds a day and the result depends on the current month.
        days = sorted({f"{prev:%Y-%m}-0{i}" for i in range(1, 4)} | {"2026-10-01"})
        bigger = {"daily": [{"date": day, "totalCost": 5} for day in days]}
        target.write_text(json.dumps(bigger), encoding="utf-8")
        result = self.run_script("monthly")
        self.assertEqual(result.returncode, 0, result.stderr)
        results = {e["file"]: e["result"] for e in self.read("monthly.last.json")["targets"]}
        self.assertEqual(results[f"{prev:%Y-%m}.json"], "frozen")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), bigger)

    def test_monthly_adds_a_new_day_to_a_larger_archive(self):
        # The archive is larger overall but lacks the day the export brings
        # (stub: 2026-10-01). Freezing must not throw that day away.
        prev = date.today().replace(day=1) - timedelta(days=1)
        target = self.data / f"{prev:%Y-%m}.json"
        target.parent.mkdir(parents=True)
        bigger = {"daily": [{"date": f"2026-09-{i:02d}", "totalCost": 5} for i in range(1, 4)]}
        target.write_text(json.dumps(bigger), encoding="utf-8")
        result = self.run_script("monthly")
        self.assertEqual(result.returncode, 0, result.stderr)
        results = {e["file"]: e["result"] for e in self.read("monthly.last.json")["targets"]}
        self.assertEqual(results[f"{prev:%Y-%m}.json"], "ok")
        dates = [d["date"] for d in json.loads(target.read_text(encoding="utf-8"))["daily"]]
        self.assertEqual(dates, ["2026-09-01", "2026-09-02", "2026-09-03", "2026-10-01"])

    def test_missing_ccusage_writes_last_with_empty_targets(self):
        dead = self.root / "not-there"
        result = self.run_script("daily", ccusage_bin=dead)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CCUSAGE_BIN", result.stderr)
        last = self.read("daily.last.json")
        self.assertNotEqual(last["exitCode"], 0)
        self.assertEqual(last["targets"], [])
        self.assertFalse((self.status / "daily.ok.json").exists())

    def test_ccusage_is_found_in_a_fixed_directory(self):
        # The scheduler's PATH does not reach nvm or npm; the fixed list does.
        result = self.run_script("daily", ccusage_bin=self.root / "not-there",
                                 CCUSAGE_SEARCH_DIRS=str(self.stub.parent))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_mode_writes_no_status(self):
        result = self.run_script("hourly")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.status.exists() and any(self.status.iterdir()))

    def test_no_temporary_files_are_left_behind(self):
        self.run_script("daily", STUB_FAIL="1")
        self.run_script("weekly")
        leftovers = [p for p in self.data.rglob("*")
                     if p.is_file() and not p.name.endswith((".json", ".log"))]
        self.assertEqual(leftovers, [])


def load_script():
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("ccusage_export", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CcusageExportInProcessTests(unittest.TestCase):
    """Cases that need a failure no stub can produce."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.stub = make_stub(self.root / "stubbin", "ccusage", STUB)
        self.module = load_script()

    def run_main(self, *args, today=None, **extra_env):
        env = scheduler_env(self.root, CCUSAGE_BIN=str(self.stub), **extra_env)
        env["PATH"] = os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, env, clear=False):
            return self.module.main([*args, "--data-dir", str(self.data)], today=today)

    def test_failed_final_replace_is_reported_as_failed(self):
        real_replace = os.replace

        def refuse_targets(src, dst):
            if str(dst).endswith(".json") and "status" not in Path(dst).parts:
                raise OSError("refused")
            return real_replace(src, dst)

        with mock.patch.object(self.module.os, "replace", side_effect=refuse_targets):
            code = self.run_main("daily")
        self.assertNotEqual(code, 0)
        status = self.data / "status"
        self.assertFalse((status / "daily.ok.json").exists())
        last = json.loads((status / "daily.last.json").read_text(encoding="utf-8"))
        self.assertNotEqual(last["exitCode"], 0)
        self.assertTrue(last["targets"])
        for entry in last["targets"]:
            self.assertEqual(entry["result"], "failed")
        month = date.today().strftime("%Y-%m")
        self.assertFalse((self.data / f"{month}.json").exists())

    def test_first_days_of_a_month_also_export_the_previous_month(self):
        code = self.run_main("daily", today=date(2026, 3, 2))
        self.assertEqual(code, 0)
        calls = (self.root / "stubbin" / "calls.log").read_text(encoding="utf-8")
        self.assertIn("daily --json --by-agent -s 2026-03-01", calls)
        self.assertIn("daily --json --by-agent -s 2026-02-01 -u 2026-02-28", calls)
        self.assertIn("claude daily --json -i -s 20260201 -u 20260228", calls)

    def results(self, job="daily"):
        last = json.loads((self.data / "status" / f"{job}.last.json")
                          .read_text(encoding="utf-8"))
        return {e["file"]: e["result"] for e in last["targets"]}

    def test_empty_new_month_is_not_created_and_counts_as_success(self):
        # 04:00 on the 1st: ccusage has no records for December yet.
        code = self.run_main("daily", today=date(2026, 12, 1),
                             STUB_EMPTY="2026-12-01,20261201")
        self.assertEqual(code, 0)
        self.assertEqual(self.results(), {
            "2026-12.json": "empty", "projects/2026-12.json": "empty",
            "2026-11.json": "ok", "projects/2026-11.json": "ok"})
        self.assertFalse((self.data / "2026-12.json").exists())
        self.assertFalse((self.data / "projects" / "2026-12.json").exists())
        self.assertTrue((self.data / "status" / "daily.ok.json").is_file())
        log = (self.data / "logs" / "daily.log").read_text(encoding="utf-8")
        self.assertIn("LEER: data/2026-12.json", log)
        self.assertIn("LEER: projects/2026-12.json", log)
        self.assertNotIn("ABBRUCH", log)

    def test_empty_export_over_an_existing_file_still_aborts(self):
        target = self.data / "2026-12.json"
        target.parent.mkdir(parents=True)
        kept = {"daily": [{"date": "2026-12-01", "totalCost": 3}]}
        target.write_text(json.dumps(kept), encoding="utf-8")
        code = self.run_main("daily", today=date(2026, 12, 5),
                             STUB_EMPTY="2026-12-01,20261201")
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), kept)
        results = self.results()
        self.assertEqual(results["2026-12.json"], "aborted")
        self.assertEqual(results["projects/2026-12.json"], "empty")

    def test_empty_export_without_archive_is_empty_for_merge_and_freeze(self):
        # The guard sits before the merge: ccusage-merge.py would otherwise
        # write the empty export as a new file or fail the check afterwards.
        self.assertEqual(self.run_main("weekly", today=date(2026, 12, 1),
                                       STUB_EMPTY="20261117"), 0)
        self.assertEqual(set(self.results("weekly").values()), {"empty"})
        self.assertEqual(list((self.data / "blocks").glob("*.json")), [])
        self.assertEqual(self.run_main("monthly", today=date(2026, 12, 1),
                                       STUB_EMPTY="2026-11-01,20261101"), 0)
        self.assertEqual(set(self.results("monthly").values()), {"empty"})
        self.assertFalse((self.data / "2026-11.json").exists())

    def test_later_days_export_only_the_current_month(self):
        self.run_main("daily", today=date(2026, 3, 4))
        calls = (self.root / "stubbin" / "calls.log").read_text(encoding="utf-8")
        self.assertNotIn("2026-02", calls)

    def test_weekly_names_the_iso_week_and_reaches_back(self):
        # 2027-01-01 belongs to ISO week 2026-W53.
        self.run_main("weekly", "--lookback-days", "14", today=date(2027, 1, 1))
        self.assertTrue((self.data / "blocks" / "2026-W53.json").is_file())
        calls = (self.root / "stubbin" / "calls.log").read_text(encoding="utf-8")
        self.assertIn("blocks --json -s 20261218", calls)

    def test_monthly_freezes_the_previous_month_across_a_year(self):
        self.run_main("monthly", today=date(2027, 1, 1))
        calls = (self.root / "stubbin" / "calls.log").read_text(encoding="utf-8")
        self.assertIn("daily --json --by-agent -s 2026-12-01 -u 2026-12-31", calls)

    def test_missing_ccusage_in_process(self):
        stderr = io.StringIO()
        env = scheduler_env(self.root, CCUSAGE_BIN=str(self.root / "gone"))
        # The real PATH could hold a real ccusage; the lookup must end empty.
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "stderr", stderr), \
                mock.patch.object(self.module.exportlib.shutil, "which", return_value=None):
            code = self.module.main(["daily", "--data-dir", str(self.data)])
        self.assertEqual(code, 1)
        self.assertIn("CCUSAGE_BIN", stderr.getvalue())
        self.assertEqual(self.results(), {})

    def test_ccusage_directory_is_put_in_front_of_path(self):
        seen = {}
        real_run_mode = self.module.run_mode

        def spy(mode, exporter, *rest):
            seen["path"] = exporter.env["PATH"]
            return real_run_mode(mode, exporter, *rest)

        with mock.patch.object(self.module, "run_mode", side_effect=spy):
            self.run_main("weekly", today=date(2026, 12, 1))
        self.assertTrue(seen["path"].startswith(str(self.stub.parent) + os.pathsep))

    def test_default_data_dir_is_used_without_option_or_variable(self):
        with mock.patch.object(self.module.exportlib, "default_data_dir",
                               return_value=self.data), \
                mock.patch.dict(os.environ, scheduler_env(self.root, CCUSAGE_BIN=str(self.stub))), \
                mock.patch.dict(os.environ, {"PATH": os.environ.get("PATH", "")}):
            os.environ.pop("CCUSAGE_DATA_DIR", None)
            code = self.module.main(["weekly"], today=date(2026, 12, 1))
        self.assertEqual(code, 0)
        self.assertTrue((self.data / "status" / "weekly.last.json").is_file())


class CcusageParseArgsTests(unittest.TestCase):
    def setUp(self):
        self.module = load_script()

    def parse(self, *argv, **env):
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "stderr", io.StringIO()):
            if "CCUSAGE_LOOKBACK_DAYS" not in env:
                os.environ.pop("CCUSAGE_LOOKBACK_DAYS", None)
            return self.module.parse_args(list(argv))

    def test_default_lookback(self):
        self.assertEqual(self.parse("daily").lookback_days, self.module.DEFAULT_LOOKBACK_DAYS)

    def test_empty_variable_means_default(self):
        self.assertEqual(self.parse("daily", CCUSAGE_LOOKBACK_DAYS="").lookback_days,
                         self.module.DEFAULT_LOOKBACK_DAYS)

    def test_variable_sets_lookback(self):
        self.assertEqual(self.parse("daily", CCUSAGE_LOOKBACK_DAYS="21").lookback_days, 21)

    def test_option_beats_variable(self):
        args = self.parse("weekly", "--lookback-days", "3", CCUSAGE_LOOKBACK_DAYS="21")
        self.assertEqual(args.lookback_days, 3)

    def test_non_numeric_variable_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught:
            self.parse("daily", CCUSAGE_LOOKBACK_DAYS="zwei")
        self.assertEqual(caught.exception.code, 2)

    def test_lookback_below_one_is_a_usage_error(self):
        for argv, env in ((("daily", "--lookback-days", "0"), {}),
                          (("daily",), {"CCUSAGE_LOOKBACK_DAYS": "-3"})):
            with self.subTest(argv=argv, env=env), self.assertRaises(SystemExit) as caught:
                self.parse(*argv, **env)
            self.assertEqual(caught.exception.code, 2)


class FakeLog:
    def __init__(self, path: Path):
        self.lines: list[str] = []
        self.path = path

    def __call__(self, message):
        self.lines.append(message)

    def stream(self):
        return open(self.path, "a", encoding="utf-8")


class ExporterFailureTests(unittest.TestCase):
    """Exporter paths behind failures of the file system or the helpers.

    ``_run`` is replaced by a script of return codes so that each helper
    outcome can be chosen without a stub per case.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name)
        self.module = load_script()
        self.log = FakeLog(self.data / "err.log")
        self.exporter = self.module.Exporter("ccusage", self.data, self.log, {})
        self.target = self.data / "blocks" / "2026-W49.json"
        self.target.parent.mkdir()

    def answer(self, *codes, stdout=b"verdict"):
        """Answers successive _run calls; a ccusage call also writes JSON."""
        queue = list(codes)
        calls = []

        def fake(args, out):
            calls.append(args)
            if hasattr(out, "write"):
                out.write(b'{"blocks": [{"id": "b"}]}')
            return subprocess.CompletedProcess(args, queue.pop(0), stdout=stdout)

        self.exporter._run = fake
        return calls

    def assert_only(self, result):
        self.assertEqual(self.exporter.targets, [f"blocks/2026-W49.json={result}"])
        self.assertEqual(sorted(p.name for p in self.target.parent.iterdir()),
                         ["2026-W49.json"] if self.target.exists() else [])

    def test_temp_file_failure_leaves_target_alone(self):
        with mock.patch.object(self.module.tempfile, "mkstemp", side_effect=OSError("full")):
            self.assertFalse(self.exporter.export("strict", self.target, "blocks"))
        self.assertIn("temporaere Datei", self.log.lines[-1])
        self.assert_only("failed")

    def test_unwritable_temp_file_counts_as_failed_run(self):
        real_open = open

        def refuse(path, *args, **kwargs):
            if str(path).startswith(str(self.target)):
                raise OSError("read-only")
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=refuse):
            self.assertFalse(self.exporter.export("strict", self.target, "blocks"))
        self.assertIn("schlug fehl", self.log.lines[-1])
        self.assert_only("failed")

    def test_merge_failure_aborts_without_touching_the_archive(self):
        self.target.write_text('{"blocks": []}', encoding="utf-8")
        calls = self.answer(0, 1)
        self.assertFalse(self.exporter.export("merge", self.target, "blocks"))
        self.assertTrue(calls[1][1].endswith("ccusage-merge.py"))
        self.assertIn("Zusammenfuehren fehlgeschlagen", self.log.lines[-1])
        self.assertEqual(self.target.read_text(encoding="utf-8"), '{"blocks": []}')
        self.assert_only("failed")

    def test_merge_unchanged_outside_freeze_is_a_failure(self):
        # UNCHANGED only means "frozen" for the freeze policy.
        self.target.write_text("{}", encoding="utf-8")
        self.answer(0, self.module.UNCHANGED)
        self.assertFalse(self.exporter.export("merge", self.target, "blocks"))
        self.assert_only("failed")

    def test_freeze_merge_without_gain_is_frozen(self):
        self.target.write_text("{}", encoding="utf-8")
        calls = self.answer(0, self.module.UNCHANGED)
        self.assertTrue(self.exporter.export("freeze", self.target, "blocks"))
        self.assertIn("--keep-larger", calls[1])
        self.assert_only("frozen")

    def test_second_temp_file_for_merge_fails(self):
        self.target.write_text("{}", encoding="utf-8")
        self.answer(0)
        real_mkstemp = self.module.tempfile.mkstemp
        made = []

        def once(*args, **kwargs):
            if made:
                raise OSError("full")
            made.append(1)
            return real_mkstemp(*args, **kwargs)

        with mock.patch.object(self.module.tempfile, "mkstemp", side_effect=once):
            self.assertFalse(self.exporter.export("merge", self.target, "blocks"))
        self.assert_only("failed")

    def test_merged_file_that_cannot_replace_the_export(self):
        self.target.write_text("{}", encoding="utf-8")
        self.answer(0, 0)
        with mock.patch.object(self.module.os, "replace", side_effect=OSError("busy")):
            self.assertFalse(self.exporter.export("merge", self.target, "blocks"))
        self.assertIn("nicht uebernommen", self.log.lines[-1])
        self.assert_only("failed")

    def test_freeze_regression_is_frozen(self):
        self.target.write_text("{}", encoding="utf-8")
        self.answer(0, 0, self.module.REGRESSION)
        self.assertTrue(self.exporter.export("freeze", self.target, "blocks"))
        self.assert_only("frozen")

    def test_successful_merge_is_installed(self):
        self.target.write_text("{}", encoding="utf-8")
        self.answer(0, 0, 0)
        self.assertTrue(self.exporter.export("merge", self.target, "blocks"))
        self.assertTrue(any(line.startswith("MERGE") for line in self.log.lines))
        self.assert_only("ok")

    def test_windows_skips_chmod(self):
        self.answer(0, 0, 0)
        with mock.patch.object(self.module.exportlib, "IS_WINDOWS", True), \
                mock.patch.object(self.module.os, "chmod") as chmod:
            self.assertTrue(self.exporter.export("strict", self.target, "blocks"))
        chmod.assert_not_called()
        self.assert_only("ok")

    def test_unlink_quietly_ignores_missing_and_none(self):
        self.module.Exporter._unlink_quietly(None)
        self.module.Exporter._unlink_quietly(str(self.data / "missing"))


if __name__ == "__main__":
    unittest.main()


CHECK = BASE_DIR / "export" / "ccusage-check.py"


class CcusageCheckTests(unittest.TestCase):
    """Exit codes of export/ccusage-check.py."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def check(self, new: str, existing: str | None = None):
        new_path = self.root / "new.json"
        new_path.write_text(new, encoding="utf-8")
        old_path = self.root / "old.json"
        if existing is not None:
            old_path.write_text(existing, encoding="utf-8")
        return subprocess.run([sys.executable, str(CHECK), str(new_path), str(old_path)],
                              capture_output=True, text=True)

    def test_valid_export_without_records_has_its_own_exit_code(self):
        result = self.check('{"daily": [], "totals": {"totalCost": 0}}')
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("keine Datensaetze", result.stderr)

    def test_empty_export_over_an_existing_file_is_also_empty(self):
        result = self.check('{"projects": {}}', '{"daily": [{"totalCost": 1}]}')
        self.assertEqual(result.returncode, 5)

    def test_broken_json_stays_exit_1(self):
        self.assertEqual(self.check('{"daily": [').returncode, 1)
        self.assertEqual(self.check('[]').returncode, 1)

    def test_export_with_records_passes(self):
        result = self.check('{"daily": [{"totalCost": 1}]}')
        self.assertEqual(result.returncode, 0, result.stderr)
