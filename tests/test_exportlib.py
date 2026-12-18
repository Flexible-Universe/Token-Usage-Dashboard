"""Tests for export/exportlib.py, imported in-process.

export/ is no package and the scripts import the module as ``exportlib``
from their own directory, so the tests do the same: one module object is
shared with tests.test_export_ccusage.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import BASE_DIR

EXPORT_DIR = BASE_DIR / "export"
if str(EXPORT_DIR) not in sys.path:
    sys.path.insert(0, str(EXPORT_DIR))
import exportlib  # noqa: E402


class _TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        patcher = mock.patch.object(exportlib.Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def platform(self, *, windows=False, macos=False):
        return mock.patch.multiple(exportlib, IS_WINDOWS=windows, IS_MACOS=macos)


class DefaultDataDirTests(_TempHome):
    def test_windows_uses_localappdata(self):
        with self.platform(windows=True), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "lad")}):
            self.assertEqual(exportlib.default_data_dir(),
                             self.root / "lad" / "Claude-Code-Usage")

    def test_windows_without_localappdata_falls_back_to_home(self):
        with self.platform(windows=True), mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(exportlib.default_data_dir(),
                             self.home / "AppData" / "Local" / "Claude-Code-Usage")

    def test_macos(self):
        with self.platform(macos=True):
            self.assertEqual(exportlib.default_data_dir(), self.home / "Library"
                             / "Application Support" / "Claude-Code-Usage")

    def test_linux_honours_xdg_data_home(self):
        with self.platform(), mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "x")}):
            self.assertEqual(exportlib.default_data_dir(), self.root / "x" / "claude-code-usage")

    def test_linux_without_xdg_data_home(self):
        with self.platform(), mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(exportlib.default_data_dir(),
                             self.home / ".local" / "share" / "claude-code-usage")


class SearchDirTests(_TempHome):
    def test_ccusage_override_is_split_and_empty_means_none(self):
        value = os.pathsep.join(["a", "", "b"])
        with mock.patch.dict(os.environ, {"CCUSAGE_SEARCH_DIRS": value}):
            self.assertEqual(exportlib.ccusage_search_dirs(), ["a", "b"])
        with mock.patch.dict(os.environ, {"CCUSAGE_SEARCH_DIRS": ""}):
            self.assertEqual(exportlib.ccusage_search_dirs(), [])

    def test_ccusage_windows(self):
        env = {"APPDATA": str(self.root / "roaming"), "LOCALAPPDATA": str(self.root / "local")}
        with self.platform(windows=True), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(exportlib.ccusage_search_dirs(), [
                str(self.root / "roaming" / "npm"), str(self.root / "local" / "pnpm"),
                str(self.root / "local" / "Volta" / "bin"), str(self.home / ".bun" / "bin")])

    def test_ccusage_windows_without_appdata_falls_back_to_home(self):
        with self.platform(windows=True), mock.patch.dict(os.environ, {}, clear=True):
            dirs = exportlib.ccusage_search_dirs()
        self.assertEqual(dirs[0], str(self.home / "AppData" / "Roaming" / "npm"))
        self.assertEqual(dirs[1], str(self.home / "AppData" / "Local" / "pnpm"))

    def test_ccusage_macos_lists_newest_nvm_first_then_homebrew(self):
        for version in ("v18.0.0", "v22.1.0"):
            (self.home / ".nvm" / "versions" / "node" / version / "bin").mkdir(parents=True)
        with self.platform(macos=True), mock.patch.dict(os.environ, {}, clear=True):
            dirs = exportlib.ccusage_search_dirs()
        nvm = self.home / ".nvm" / "versions" / "node"
        self.assertEqual(dirs[:2], [str(nvm / "v22.1.0" / "bin"), str(nvm / "v18.0.0" / "bin")])
        self.assertIn(str(self.home / ".volta" / "bin"), dirs)
        self.assertEqual(dirs[-2:], ["/opt/homebrew/bin", "/usr/local/bin"])

    def test_ccusage_linux(self):
        with self.platform(), mock.patch.dict(os.environ, {}, clear=True):
            dirs = exportlib.ccusage_search_dirs()
        self.assertEqual(dirs[0], str(self.home / ".volta" / "bin"))
        self.assertEqual(dirs[-3:], ["/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin",
                                     "/usr/bin"])

    def test_rtk_override(self):
        with mock.patch.dict(os.environ, {"RTK_SEARCH_DIRS": "only"}):
            self.assertEqual(exportlib.rtk_search_dirs(), ["only"])

    def test_rtk_per_platform(self):
        cargo = str(self.home / ".cargo" / "bin")
        local = str(self.home / ".local" / "bin")
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.platform(windows=True):
                self.assertEqual(exportlib.rtk_search_dirs(), [cargo])
            with self.platform(macos=True):
                self.assertEqual(exportlib.rtk_search_dirs(),
                                 ["/opt/homebrew/bin", "/usr/local/bin", cargo, local])
            with self.platform():
                self.assertEqual(exportlib.rtk_search_dirs(),
                                 [cargo, local, "/usr/local/bin",
                                  "/home/linuxbrew/.linuxbrew/bin"])


class FindBinaryTests(_TempHome):
    def executable(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_executable_names_per_platform(self):
        with self.platform():
            self.assertEqual(exportlib._executable_names("rtk"), ["rtk"])
        with self.platform(windows=True), \
                mock.patch.dict(os.environ, {"PATHEXT": ".EXE;;.CMD"}):
            self.assertEqual(exportlib._executable_names("rtk"),
                             ["rtk.exe", "rtk.cmd", "rtk"])
        with self.platform(windows=True), mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(exportlib._executable_names("x"),
                             ["x.com", "x.exe", "x.bat", "x.cmd", "x"])

    def test_explicit_wins_over_variable(self):
        explicit = self.executable(self.root / "a" / "tool")
        named = self.executable(self.root / "b" / "tool")
        with mock.patch.dict(os.environ, {"TOOL_BIN": str(named)}):
            self.assertEqual(exportlib.find_binary("tool", "TOOL_BIN", [], str(explicit)),
                             str(explicit))

    def test_unusable_explicit_falls_back_to_variable(self):
        named = self.executable(self.root / "b" / "tool")
        with mock.patch.dict(os.environ, {"TOOL_BIN": str(named)}):
            self.assertEqual(exportlib.find_binary("tool", "TOOL_BIN", [],
                                                   str(self.root / "gone")), str(named))

    @unittest.skipIf(os.name == "nt", "POSIX execute bit")
    def test_search_dirs_skip_non_executable_files(self):
        plain = self.root / "first" / "tool"
        plain.parent.mkdir()
        plain.write_text("", encoding="utf-8")
        plain.chmod(0o644)
        found = self.executable(self.root / "second" / "tool")
        with mock.patch.dict(os.environ, {}, clear=True), self.platform():
            result = exportlib.find_binary("tool", "TOOL_BIN",
                                           [str(plain.parent), str(found.parent)])
        self.assertEqual(result, str(found))

    def test_windows_search_takes_the_cmd_wrapper(self):
        wrapper = self.root / "npm" / "ccusage.cmd"
        wrapper.parent.mkdir()
        wrapper.write_text("", encoding="utf-8")
        with self.platform(windows=True), \
                mock.patch.dict(os.environ, {"PATHEXT": ".EXE;.CMD"}, clear=True):
            self.assertEqual(exportlib.find_binary("ccusage", "CCUSAGE_BIN",
                                                   [str(wrapper.parent)]), str(wrapper))

    def test_path_is_the_last_resort(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(exportlib.shutil, "which", return_value="/p/tool") as which:
            self.assertEqual(exportlib.find_binary("tool", "TOOL_BIN",
                                                   [str(self.root / "empty")]), "/p/tool")
        which.assert_called_once_with("tool")


class SmallHelperTests(unittest.TestCase):
    def test_child_kwargs(self):
        with mock.patch.object(exportlib, "IS_WINDOWS", False):
            self.assertEqual(exportlib.child_kwargs(), {})
        with mock.patch.object(exportlib, "IS_WINDOWS", True), \
                mock.patch.object(exportlib.subprocess, "CREATE_NO_WINDOW", 0x08000000,
                                  create=True):
            self.assertEqual(exportlib.child_kwargs(), {"creationflags": 0x08000000})

    def test_helper_points_next_to_the_module(self):
        cmd = exportlib.helper("export-status.py")
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(Path(cmd[1]), EXPORT_DIR.resolve() / "export-status.py")

    def test_utc_stamp_format(self):
        self.assertRegex(exportlib.utc_stamp(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_say_writes_to_stderr_and_survives_pythonw(self):
        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            exportlib.say("hello")
        self.assertEqual(buf.getvalue(), "hello\n")
        with mock.patch.object(sys, "stderr", None):
            exportlib.say("nobody listens")


class RunLogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "run.log"
        self.log = exportlib.RunLog(self.path)

    def test_lines_are_appended_with_a_stamp(self):
        self.log("one")
        self.log("two")
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d  one$")

    def test_trim_without_file_does_nothing(self):
        self.log.trim()
        self.assertFalse(self.path.exists())

    def test_trim_keeps_short_logs_untouched(self):
        self.path.write_text("a\nb\n", encoding="utf-8")
        self.log.trim()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "a\nb\n")

    def test_trim_keeps_the_newest_lines(self):
        keep = exportlib.LOG_KEEP_LINES
        self.path.write_text("".join(f"{i}\n" for i in range(keep + 5)), encoding="utf-8")
        self.log.trim()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), keep)
        self.assertEqual(lines[0], "5")
        self.assertEqual(lines[-1], str(keep + 4))
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["run.log"])


class WriteStatusTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.log = exportlib.RunLog(self.root / "run.log")

    def call(self, **kwargs):
        exportlib.write_status(self.log, self.root / "status", "weekly",
                               "2026-12-01T00:00:00Z", 0, ["a.json=ok", "b.json=empty"],
                               **kwargs)

    def log_text(self):
        return self.log.path.read_text(encoding="utf-8") if self.log.path.exists() else ""

    def test_arguments_and_success(self):
        done = subprocess.CompletedProcess([], 0)
        with mock.patch.object(exportlib.subprocess, "run", return_value=done) as run:
            self.call(lookback_days=9)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--lookback-days") + 1], "9")
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--target"],
                         ["a.json=ok", "b.json=empty"])
        self.assertNotIn("FEHLER", self.log_text())

    def test_without_lookback_days(self):
        done = subprocess.CompletedProcess([], 0)
        with mock.patch.object(exportlib.subprocess, "run", return_value=done) as run:
            self.call()
        self.assertNotIn("--lookback-days", run.call_args.args[0])

    def test_failing_helper_is_logged(self):
        failed = subprocess.CompletedProcess([], 2)
        with mock.patch.object(exportlib.subprocess, "run", return_value=failed):
            self.call()
        self.assertIn("FEHLER: Status nicht geschrieben", self.log_text())

    def test_unstartable_helper_is_logged(self):
        with mock.patch.object(exportlib.subprocess, "run", side_effect=OSError("no")):
            self.call()
        self.assertIn("FEHLER: Status nicht geschrieben", self.log_text())

    def test_real_helper_writes_the_status_file(self):
        self.call(lookback_days=9)
        self.assertTrue((self.root / "status" / "weekly.last.json").is_file(), self.log_text())


if __name__ == "__main__":
    unittest.main()
