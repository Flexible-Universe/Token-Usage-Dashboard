"""Unit tests for the branches of install.py that the end-to-end runs miss.

The installer is loaded in-process. run_command, the single gate to the
scheduler tools, is replaced in every test, and the platform flags are
patched instead of relying on the host, so Windows and Linux paths run on
any machine without touching a real scheduler or the real home.
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from tests.test_install import SCRIPT, load_installer


def done(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class InstallerUnit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.data = self.tmp / "data"
        self.inst = load_installer()
        self.commands: list[list[str]] = []
        self.answers: dict[tuple[str, ...], subprocess.CompletedProcess] = {}

        def fake(cmd, input_text=None):
            self.commands.append(cmd)
            for prefix, answer in self.answers.items():
                if tuple(cmd[:len(prefix)]) == prefix:
                    if isinstance(answer, BaseException):
                        raise answer
                    return answer
            return done(1)

        self.patch(self.inst, "run_command", side_effect=fake)
        env = mock.patch.dict(os.environ, {"HOME": str(self.tmp),
                                           "XDG_CONFIG_HOME": str(self.tmp / ".config"),
                                           "XDG_DATA_HOME": str(self.tmp / ".local" / "share"),
                                           "APPDATA": str(self.tmp / "Roaming"),
                                           "LOCALAPPDATA": str(self.tmp / "Local")})
        env.start()
        self.addCleanup(env.stop)
        self.stdout = StringIO()
        quiet = redirect_stdout(self.stdout)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.out = self.inst.Output()

    def patch(self, target, name, **kwargs):
        patcher = mock.patch.object(target, name, **kwargs)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def platform(self, name):
        self.patch(self.inst, "IS_WINDOWS", new=name == "windows")
        self.patch(self.inst, "IS_MACOS", new=name == "macos")
        self.patch(self.inst, "PLATFORM", new=name)

    def ctx(self, dry_run=False, prefix="pfx", ccusage="/t/ccusage", rtk="/t/rtk"):
        return self.inst.Context(self.data, ["/usr/bin/python3"], ccusage, rtk, prefix,
                                 dry_run, self.out)

    def job(self, name):
        return self.inst._job(name)

    def called(self, *prefix):
        return [cmd for cmd in self.commands if cmd[:len(prefix)] == list(prefix)]


class ModuleTests(InstallerUnit):
    def test_too_old_python_stops_before_any_import(self):
        with mock.patch.object(sys, "version_info", (3, 10, 4)), \
                self.assertRaises(SystemExit) as caught:
            load_installer()
        self.assertIn("3.10 ist zu alt", str(caught.exception.code))

    def test_platform_name_per_flag(self):
        self.platform("windows")
        self.assertEqual(self.inst._platform_name(), "windows")
        self.platform("linux")
        self.assertEqual(self.inst._platform_name(), "linux")

    def test_script_entry_point_exits_with_main_result(self):
        with mock.patch.object(sys, "argv", [str(SCRIPT), "--help"]), \
                self.assertRaises(SystemExit) as caught:
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--remove-jobs", self.stdout.getvalue())


class CommandGateTests(InstallerUnit):
    def test_run_command_replaces_undecodable_output(self):
        real = load_installer()
        with mock.patch.object(real.subprocess, "run", return_value=done()) as run:
            real.run_command(["schtasks", "/Query"], "in")
        run.assert_called_once_with(["schtasks", "/Query"], input="in", capture_output=True,
                                    text=True, errors="replace")

    def test_checked_turns_a_start_failure_into_install_error(self):
        self.answers[("launchctl",)] = FileNotFoundError("nope")
        with self.assertRaises(self.inst.InstallError) as caught:
            self.inst._checked(["launchctl", "load"])
        self.assertIn("launchctl konnte nicht gestartet werden", str(caught.exception))

    def test_checked_reports_exit_code_and_detail(self):
        self.answers[("crontab",)] = done(3, stdout="", stderr=" kaputt \n")
        with self.assertRaises(self.inst.InstallError) as caught:
            self.inst._checked(["crontab", "-"])
        self.assertEqual(str(caught.exception), "crontab - schlug fehl (Exitcode 3): kaputt")

    def test_scheduler_base_is_abstract(self):
        base = self.inst.Scheduler(self.ctx())
        job = self.job("ccusage-daily")
        for method in (base.install, base.remove, base.exists):
            with self.assertRaises(NotImplementedError):
                method(job)


class LaunchdTests(InstallerUnit):
    def setUp(self):
        super().setUp()
        self.agents = self.tmp / "LaunchAgents"
        self.patch(self.inst.Launchd, "agents_dir", return_value=self.agents)

    def test_dry_run_writes_nothing_and_loads_nothing(self):
        self.inst.Launchd(self.ctx(dry_run=True)).install(self.job("ccusage-daily"))
        self.assertFalse(self.agents.exists())
        self.assertEqual(self.commands, [])
        self.assertIn("[Trockenlauf] laden: pfx.ccusage-daily", self.stdout.getvalue())

    def test_loaded_job_is_unloaded_before_rewrite(self):
        self.answers[("launchctl", "list")] = done(0)
        self.answers[("launchctl", "load")] = done(0)
        scheduler = self.inst.Launchd(self.ctx())
        scheduler.install(self.job("ccusage-daily"))
        verbs = [cmd[1] for cmd in self.commands]
        self.assertEqual(verbs, ["list", "unload", "load"])
        self.assertTrue(scheduler.exists(self.job("ccusage-daily")))
        self.assertFalse(scheduler.exists(self.job("rtk-daily")))

    def test_remove_skips_missing_and_dry_run_keeps_the_file(self):
        target = self.agents / "pfx.ccusage-daily.plist"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"x")
        scheduler = self.inst.Launchd(self.ctx(dry_run=True))
        scheduler.remove(self.job("rtk-daily"))
        scheduler.remove(self.job("ccusage-daily"))
        self.assertTrue(target.exists())
        self.assertEqual(self.commands, [])
        self.assertIn("entladen und loeschen", self.stdout.getvalue())


class SystemdTests(InstallerUnit):
    def units(self):
        return self.tmp / ".config" / "systemd" / "user"

    def test_dry_run_install_and_finish_change_nothing(self):
        scheduler = self.inst.Systemd(self.ctx(dry_run=True))
        scheduler.install(self.job("ccusage-weekly"))
        scheduler.finish()
        self.assertFalse(self.units().exists())
        self.assertEqual(self.commands, [])
        self.assertIn("(Sun *-*-* 04:30:00)", self.stdout.getvalue())

    def test_remove_disables_deletes_and_reloads(self):
        self.answers[("systemctl",)] = done(0)
        scheduler = self.inst.Systemd(self.ctx())
        job = self.job("ccusage-daily")
        service, timer = scheduler.paths(job)
        service.parent.mkdir(parents=True)
        timer.write_text("t", encoding="utf-8")
        self.assertTrue(scheduler.exists(job))
        scheduler.remove(self.job("rtk-daily"))
        scheduler.remove(job)
        scheduler.finish()
        self.assertFalse(timer.exists())
        self.assertEqual(self.commands, [
            ["systemctl", "--user", "disable", "--now", timer.name],
            ["systemctl", "--user", "daemon-reload"]])

    def test_remove_dry_run_only_announces(self):
        scheduler = self.inst.Systemd(self.ctx(dry_run=True))
        service, timer = scheduler.paths(self.job("ccusage-daily"))
        service.parent.mkdir(parents=True)
        service.write_text("s", encoding="utf-8")
        scheduler.remove(self.job("ccusage-daily"))
        self.assertTrue(service.exists())
        self.assertIn(f"abschalten und loeschen: {timer.name}", self.stdout.getvalue())

    def test_available_needs_systemctl_and_a_user_session(self):
        with mock.patch.object(self.inst.shutil, "which", return_value=None):
            self.assertFalse(self.inst.Systemd.available())
        with mock.patch.object(self.inst.shutil, "which", return_value="/bin/systemctl"):
            self.answers[("systemctl",)] = OSError("gone")
            self.assertFalse(self.inst.Systemd.available())
            self.answers[("systemctl",)] = done(0)
            self.assertTrue(self.inst.Systemd.available())


class CronTests(InstallerUnit):
    def test_crontab_that_cannot_start_is_an_install_error(self):
        self.answers[("crontab", "-l")] = OSError("no binary")
        cron = self.inst.Cron(self.ctx())
        with self.assertRaises(self.inst.InstallError):
            cron.current()

    def test_exists_reads_only_our_block(self):
        cron = self.inst.Cron(self.ctx())
        self.answers[("crontab", "-l")] = done(0, "15 * * * * /x/rtk-export.py\n")
        self.assertFalse(cron.exists(self.job("rtk-daily")), "foreign line outside the block")
        begin, end = cron.markers()
        block = "\n".join([begin, cron.line(self.job("ccusage-weekly")), end]) + "\n"
        self.answers[("crontab", "-l")] = done(0, block)
        self.assertTrue(cron.exists(self.job("ccusage-weekly")))
        self.assertFalse(cron.exists(self.job("ccusage-daily")))
        self.assertFalse(cron.exists(self.job("rtk-daily")))

    def test_dry_run_shows_the_line_and_writes_no_crontab(self):
        cron = self.inst.Cron(self.ctx(dry_run=True))
        cron.install(self.job("ccusage-monthly"))
        cron.finish()
        self.assertEqual(self.commands, [])
        self.assertIn("cron-Zeile: 0 5 1 * * ", self.stdout.getvalue())


class SchtasksTests(InstallerUnit):
    def setUp(self):
        super().setUp()
        (self.data / "logs").mkdir(parents=True)

    def test_install_hands_over_utf16_xml_and_deletes_it(self):
        seen = {}

        def create(cmd, input_text=None):
            self.commands.append(cmd)
            xml = Path(cmd[cmd.index("/XML") + 1])
            seen["xml"] = xml.read_text(encoding="utf-16")
            return done(0)

        self.inst.run_command.side_effect = create
        self.inst.Schtasks(self.ctx()).install(self.job("ccusage-weekly"))
        self.assertEqual(self.commands[0][:4], ["schtasks", "/Create", "/TN", "\\pfx\\ccusage-weekly"])
        self.assertIn("<Sunday />", seen["xml"])
        self.assertEqual(list((self.data / "logs").iterdir()), [])

    def test_failed_create_still_deletes_the_xml(self):
        self.answers[("schtasks", "/Create")] = done(1, stderr="Zugriff verweigert")
        schtasks = self.inst.Schtasks(self.ctx())
        job = self.job("ccusage-daily")
        with self.assertRaises(self.inst.InstallError):
            schtasks.install(job)
        self.assertEqual(list((self.data / "logs").iterdir()), [])

    def test_dry_run_install_runs_nothing(self):
        self.inst.Schtasks(self.ctx(dry_run=True)).install(self.job("ccusage-daily"))
        self.assertEqual(self.commands, [])
        self.assertIn("Aufgabe anlegen: \\pfx\\ccusage-daily", self.stdout.getvalue())

    def test_remove_deletes_only_existing_tasks(self):
        self.answers[("schtasks", "/Query", "/TN", "\\pfx\\ccusage-daily")] = done(0)
        self.answers[("schtasks", "/Delete")] = done(0)
        scheduler = self.inst.Schtasks(self.ctx())
        scheduler.remove(self.job("rtk-daily"))
        scheduler.remove(self.job("ccusage-daily"))
        self.assertEqual(self.called("schtasks", "/Delete"),
                         [["schtasks", "/Delete", "/TN", "\\pfx\\ccusage-daily", "/F"]])
        self.assertIn("StartWhenAvailable", scheduler.notes()[0])

    def test_remove_dry_run_only_announces(self):
        self.answers[("schtasks", "/Query")] = done(0)
        self.inst.Schtasks(self.ctx(dry_run=True)).remove(self.job("ccusage-daily"))
        self.assertEqual(self.called("schtasks", "/Delete"), [])
        self.assertIn("Aufgabe loeschen", self.stdout.getvalue())


class PlatformChoiceTests(InstallerUnit):
    def test_pick_scheduler_per_platform(self):
        self.platform("windows")
        self.assertEqual(self.inst.pick_scheduler("auto"), "schtasks")
        self.platform("macos")
        self.assertEqual(self.inst.pick_scheduler("auto"), "launchd")
        self.platform("linux")
        with mock.patch.object(self.inst.Systemd, "available", return_value=True):
            self.assertEqual(self.inst.pick_scheduler("auto"), "systemd")
        with mock.patch.object(self.inst.Systemd, "available", return_value=False):
            with mock.patch.object(self.inst.shutil, "which", return_value="/usr/bin/crontab"):
                self.assertEqual(self.inst.pick_scheduler("auto"), "cron")
            with mock.patch.object(self.inst.shutil, "which", return_value=None), \
                    self.assertRaises(self.inst.InstallError) as caught:
                self.inst.pick_scheduler("auto")
        self.assertEqual(caught.exception.code, 2)

    def test_default_app_dir_on_linux_and_windows(self):
        self.platform("linux")
        self.assertEqual(self.inst.default_app_dir(),
                         self.tmp / ".local" / "share" / "token-usage-dashboard")
        self.platform("windows")
        self.assertEqual(self.inst.default_app_dir(),
                         self.tmp / "Local" / "Programs" / "Token-Usage-Dashboard")

    def test_python_check_survives_a_missing_interpreter(self):
        self.answers[("/nope",)] = OSError("missing")
        self.assertFalse(self.inst._python_ok(["/nope"]))

    def test_job_python_prefers_a_working_python3(self):
        self.platform("linux")
        self.answers[("/opt/bin/python3",)] = done(0)
        with mock.patch.object(self.inst.shutil, "which", return_value="/opt/bin/python3"):
            self.assertEqual(self.inst.job_python(), ["/opt/bin/python3"])

    def test_windows_prefers_the_py_launcher(self):
        self.platform("windows")
        self.answers[("C:/py.exe", "-3")] = done(0)
        tools = {"py": "C:/py.exe", "pyw": "C:/pyw.exe"}
        with mock.patch.object(self.inst.shutil, "which", side_effect=tools.get):
            self.assertEqual(self.inst.job_python(), ["C:/pyw.exe", "-3"])
            self.assertEqual(self.inst.console_python(), ["C:/py.exe", "-3"])

    def test_windows_without_launcher_uses_the_windowless_sibling(self):
        self.platform("windows")
        python = self.tmp / "python.exe"
        python.write_text("", encoding="utf-8")
        (self.tmp / "pythonw.exe").write_text("", encoding="utf-8")
        with mock.patch.object(self.inst.shutil, "which", return_value=None), \
                mock.patch.object(self.inst.sys, "executable", str(python)):
            self.assertEqual(self.inst.job_python(), [str(self.tmp / "pythonw.exe")])
            self.assertEqual(self.inst.console_python(), [str(python)])

    def test_console_python_off_windows_is_the_job_python(self):
        self.platform("linux")
        with mock.patch.object(self.inst, "job_python", return_value=["/p"]):
            self.assertEqual(self.inst.console_python(), ["/p"])

    def test_probe_rtk_rejects_timeouts_and_non_json(self):
        with mock.patch.object(self.inst.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("rtk", 60)):
            self.assertFalse(self.inst.probe_rtk("/x/rtk"))
        with mock.patch.object(self.inst.subprocess, "run", return_value=done(0, b"rtk 1")):
            self.assertFalse(self.inst.probe_rtk("/x/rtk"))

    def test_dropbox_is_risky_everywhere(self):
        self.platform("linux")
        self.assertTrue(self.inst.risky_location(Path("/home/u/Dropbox/data")))
        self.assertFalse(self.inst.risky_location(Path("/home/u/data")))

    def test_onedrive_is_risky_on_windows(self):
        self.platform("windows")
        with mock.patch.dict(os.environ, {"OneDrive": "C:\\Users\\u\\OneDrive\\"}):
            self.assertTrue(self.inst.risky_location(Path("C:\\Users\\U\\onedrive\\data")))
            self.assertFalse(self.inst.risky_location(Path("C:\\Users\\u\\OneDriveX\\data")))


class FileStepTests(InstallerUnit):
    def test_copy_file_needs_a_source(self):
        with self.assertRaises(self.inst.InstallError):
            self.inst.copy_file(self.tmp / "missing", self.tmp / "t", force=False,
                                dry_run=False, out=self.out, label="x")

    def test_copy_file_keeps_a_local_edit_without_force(self):
        source, target = self.tmp / "s", self.tmp / "t"
        source.write_text("new", encoding="utf-8")
        target.write_text("edited", encoding="utf-8")
        self.inst.copy_file(source, target, force=False, dry_run=False, out=self.out, label="x")
        self.assertEqual(target.read_text(encoding="utf-8"), "edited")
        self.assertIn("Mit --force", self.out.notes[0])

    def source_with(self, template: str | None):
        source = self.tmp / "src"
        source.mkdir()
        if template is not None:
            (source / "config.example.toml").write_text(template, encoding="utf-8")
        self.patch(self.inst, "SOURCE_DIR", new=source)

    def test_unreadable_config_is_reported_not_replaced(self):
        app = self.tmp / "app"
        app.mkdir()
        (app / "config.toml").write_text("[data\n", encoding="utf-8")
        self.inst.write_config(app, self.data, False, self.out)
        self.assertIn("nicht lesbar", self.out.notes[0])
        self.assertEqual((app / "config.toml").read_text(encoding="utf-8"), "[data\n")

    def test_config_needs_the_template(self):
        self.source_with(None)
        with self.assertRaises(self.inst.InstallError):
            self.inst.write_config(self.tmp / "app", self.data, False, self.out)

    def test_config_dry_run_writes_nothing(self):
        self.source_with('[data]\ndirectory = "x"\n')
        self.inst.write_config(self.tmp / "app", self.data, True, self.out)
        self.assertFalse((self.tmp / "app").exists())

    def test_config_replaces_only_the_first_directory_line(self):
        self.source_with('# directory comment\n[data]\n  directory = "x"\n[b]\ndirectory = "y"\n')
        data = self.tmp / "d\u00fcr"
        self.inst.write_config(self.tmp / "app", data, False, self.out)
        text = (self.tmp / "app" / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(text, '# directory comment\n[data]\n  directory = '
                               f'{json.dumps(str(data), ensure_ascii=False)}\n'
                               '[b]\ndirectory = "y"\n')

    def test_template_without_directory_line_is_an_error(self):
        self.source_with("[data]\n")
        with self.assertRaises(self.inst.InstallError):
            self.inst.write_config(self.tmp / "app", self.data, False, self.out)
        self.assertFalse((self.tmp / "app" / "config.toml").exists())

    def test_release_manifest_variants(self):
        self.source_with(None)
        manifest = self.inst.SOURCE_DIR / "RELEASE.json"
        manifest.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(self.inst.InstallError, "unlesbar"):
            self.inst.release_manifest()
        manifest.write_text('{"files": "app.py"}', encoding="utf-8")
        with self.assertRaisesRegex(self.inst.InstallError, "keine Dateiliste"):
            self.inst.release_manifest()
        manifest.write_text('{"files": ["app.py"]}', encoding="utf-8")
        self.assertEqual(self.inst.release_manifest(), {"files": ["app.py"]})

    def test_posix_launcher_is_executable_and_pins_python(self):
        self.platform("linux")
        self.patch(self.inst, "console_python", return_value=["/opt/my python/python3"])
        target = self.inst.write_launcher(self.tmp, False, self.out)
        self.assertEqual(target.name, "start-dashboard.sh")
        self.assertIn("exec '/opt/my python/python3' app.py \"$@\"\n",
                      target.read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertTrue(os.access(target, os.X_OK))

    def test_windows_launcher_quotes_the_interpreter(self):
        self.platform("windows")
        self.patch(self.inst, "console_python", return_value=["C:\\Program Files\\py.exe", "-3"])
        target = self.inst.write_launcher(self.tmp, False, self.out)
        text = target.read_bytes().decode("utf-8")
        self.assertEqual(target.name, "start-dashboard.cmd")
        self.assertIn('\r\n"C:\\Program Files\\py.exe" -3 app.py %*\r\n', text)
        self.assertTrue(text.startswith("@echo off\r\nchcp 65001"))

    def test_launcher_dry_run(self):
        self.platform("linux")
        self.patch(self.inst, "console_python", return_value=["/p"])
        target = self.inst.write_launcher(self.tmp, True, self.out)
        self.assertFalse(target.exists())

    def test_shortcut_dry_run_starts_no_powershell(self):
        link = self.tmp / "menu" / "x.lnk"
        self.inst.write_shortcut(link, "t", "", self.tmp, True, self.out)
        self.assertEqual(self.commands, [])
        self.assertFalse(link.parent.exists())


class StepTests(InstallerUnit):
    def test_parse_args_rejects_app_dir_outside_a_release(self):
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
            self.inst.parse_args(["--app-dir", "/x"], release=False)
        self.assertIn("nur beim Release-Paket", err.getvalue())

    def test_parse_args_rejects_prefix_without_jobs_in_a_release(self):
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
            self.inst.parse_args(["--no-jobs", "--label-prefix", "x"], release=True)
        self.assertIn("--label-prefix", err.getvalue())

    def test_keyboard_interrupt_returns_130(self):
        self.patch(self.inst, "_main", side_effect=KeyboardInterrupt)
        with redirect_stderr(StringIO()) as err:
            self.assertEqual(self.inst.main([]), 130)
        self.assertIn("Abgebrochen", err.getvalue())

    def test_plan_names_a_missing_scheduler(self):
        args = argparse.Namespace(jobs=True, dry_run=False)
        self.inst._print_plan(args, self.tmp, self.data, "cron",
                              self.inst.InstallError("x"), "p")
        self.assertIn("ja, aber kein Planer gefunden", self.stdout.getvalue())

    def test_missing_ccusage_and_foreign_rtk_become_notes(self):
        with mock.patch.object(self.inst.exportlib, "find_binary", return_value=None):
            self.assertIsNone(self.inst._find_ccusage(self.out))
        with mock.patch.object(self.inst.exportlib, "find_binary", return_value="/x/rtk"), \
                mock.patch.object(self.inst, "probe_rtk", return_value=False):
            self.assertIsNone(self.inst._find_rtk(self.out))
        self.assertIn("npm install -g ccusage", self.out.notes[0])
        self.assertIn("rtk gefunden (/x/rtk), liefert aber kein JSON", self.out.notes[1])

    def ask(self, typed, demo=False):
        with mock.patch.object(self.inst.sys, "stdin", StringIO(typed)):
            return self.inst._ask_for_demo(demo, self.out)

    def test_demo_dialog(self):
        self.assertTrue(self.ask("", demo=True))
        self.assertTrue(self.ask("x\n D \n"))
        self.assertIn("Bitte a oder d eingeben", self.stdout.getvalue())
        for typed, text in (("a\n", "auf Wunsch"), ("", "Keine Auswahl")):
            with self.assertRaises(self.inst.InstallError) as caught:
                self.ask(typed)
            self.assertEqual(caught.exception.code, 2)
            self.assertIn(text, str(caught.exception))

    def test_jobs_wanted_guards(self):
        wanted = self.inst._jobs_wanted
        yes, no = argparse.Namespace(jobs=True), argparse.Namespace(jobs=False)
        self.assertFalse(wanted(no, False, "cron", None, self.out))
        self.assertFalse(wanted(yes, True, "cron", None, self.out))
        self.assertIn("Demo-Modus", self.out.notes[0])
        error = self.inst.InstallError("kein Planer")
        with self.assertRaises(self.inst.InstallError) as caught:
            wanted(yes, False, "cron", error, self.out)
        self.assertIs(caught.exception, error)
        self.platform("linux")
        for name in ("launchd", "schtasks"):
            with self.assertRaises(self.inst.InstallError):
                wanted(yes, False, name, None, self.out)
        self.assertTrue(wanted(yes, False, "systemd", None, self.out))
        self.platform("windows")
        with self.assertRaisesRegex(self.inst.InstallError, "cron gibt es unter Windows"):
            wanted(yes, False, "cron", None, self.out)

    def test_demo_refuses_a_data_dir_with_data(self):
        (self.data / "projects").mkdir(parents=True)
        (self.data / "projects" / "2026-01.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(self.inst.InstallError, "Demo-Modus abgebrochen"):
            self.inst._check_locations(self.tmp, self.data, True, self.out)

    def test_synchronised_folder_gets_a_note(self):
        self.platform("linux")
        risky = self.tmp / "Dropbox" / "d"
        self.inst._check_locations(self.tmp, risky, False, self.out)
        self.assertEqual(len(self.out.notes), 1)
        self.assertIn(str(risky), self.out.notes[0])

    def test_install_application_copies_the_manifest_files(self):
        source = self.tmp / "src"
        source.mkdir()
        (source / "app.py").write_text("a", encoding="utf-8")
        (source / "style.css").write_text("c", encoding="utf-8")
        self.patch(self.inst, "SOURCE_DIR", new=source)
        app = self.tmp / "app"
        self.inst._install_application({"files": ["app.py", "style.css"]}, app, False, self.out)
        self.assertEqual((app / "style.css").read_text(encoding="utf-8"), "c")
        if os.name != "nt":
            self.assertTrue(os.access(app / "app.py", os.X_OK))
            self.assertFalse(os.access(app / "style.css", os.X_OK))
        self.inst._install_application({"files": ["app.py"]}, source, False, self.out)
        self.assertIn("bereits am Zielort", self.stdout.getvalue())

    def test_demo_data_dirs_leave_out_status(self):
        self.inst._create_data_dirs(self.data, True, False, False, self.out)
        self.assertTrue((self.data / "rtk").is_dir())
        self.assertFalse((self.data / "status").exists())

    def test_rtk_leftovers_name_the_job(self):
        (self.data / "rtk").mkdir(parents=True)
        cron = self.inst.Cron(self.ctx())
        self.answers[("crontab", "-l")] = done(1, stderr="no crontab for u")
        self.inst._note_rtk_leftovers(cron, self.data, self.out)
        self.assertIn("pfx.rtk-daily", self.out.notes[0])

    def test_demo_data_dry_run_failure_and_success(self):
        self.inst._write_demo_data(self.data, True, self.out)
        self.assertIn("Demo-Daten erzeugen", self.stdout.getvalue())
        with mock.patch.object(self.inst.subprocess, "run",
                               return_value=done(1, stderr="boom\n")):
            with self.assertRaisesRegex(self.inst.InstallError, "nicht erzeugt: boom$"):
                self.inst._write_demo_data(self.data, False, self.out)
        with mock.patch.object(self.inst.subprocess, "run", return_value=done(0)) as run:
            self.inst._write_demo_data(self.data, False, self.out)
        self.assertEqual(run.call_args.args[0][-2:], ["--out", str(self.data)])

    def test_stale_shell_scripts_get_a_note(self):
        (self.data / "bin").mkdir(parents=True)
        (self.data / "bin" / "rtk-export.sh").write_text("", encoding="utf-8")
        self.inst._copy_export_scripts(self.data, False, True, self.out)
        self.assertIn("rtk-export.sh", self.out.notes[-1])

    def test_start_menu_link_points_at_the_launcher(self):
        launcher = self.tmp / "start-dashboard.cmd"
        self.inst._write_start_menu_link(launcher, self.tmp, True, self.out)
        link = (self.tmp / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                / "Token-Usage-Dashboard.lnk")
        self.assertIn(f"Verknuepfung anlegen: {link}", self.stdout.getvalue())

    def test_result_without_notes_on_windows(self):
        self.platform("windows")
        self.inst._print_result(self.out, False, None, self.tmp)
        text = self.stdout.getvalue()
        self.assertIn("keine Hinweise.", text)
        self.assertIn(f'cd /d "{self.tmp}" && py -3 app.py', text)

    def test_result_names_the_start_script(self):
        launcher = self.tmp / "start-dashboard.sh"
        self.inst._print_result(self.out, False, launcher, self.tmp)
        self.assertIn(f"Starten mit:\n  {launcher}\n", self.stdout.getvalue())

    def test_resolve_app_dir_and_scheduler(self):
        args = argparse.Namespace(app_dir=None)
        self.platform("linux")
        self.assertEqual(self.inst._resolve_app_dir(args, True), self.inst.default_app_dir())
        args.app_dir = str(self.tmp / "a")
        self.assertEqual(self.inst._resolve_app_dir(args, True), self.tmp / "a")
        error = self.inst.InstallError("none")
        with mock.patch.object(self.inst, "pick_scheduler", side_effect=error):
            self.assertEqual(self.inst._resolve_scheduler("auto"), ("cron", error))

    def test_store_python_gets_a_note_and_no_tools_ask_for_demo(self):
        self.platform("windows")
        self.patch(self.inst, "_find_ccusage", return_value=None)
        self.patch(self.inst, "_find_rtk", return_value=None)
        store = "C:\\Users\\u\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe"
        with mock.patch.object(self.inst.sys, "executable", store):
            result = self.inst._check_requirements(True, self.out)
        self.assertEqual(result, (None, None, True))
        self.assertIn("Microsoft Store", self.out.notes[0])

    def test_first_export_notes_each_failed_run(self):
        answers = [OSError("x"), done(1), done(0)]
        with mock.patch.object(self.inst.subprocess, "run", side_effect=answers) as run:
            self.inst.first_export(self.data, "/t/ccusage", "/t/rtk", self.out)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(len(self.out.notes), 2)
        self.assertIn("ccusage daily fehlgeschlagen", self.out.notes[0])
        self.assertIn("ccusage weekly fehlgeschlagen", self.out.notes[1])
        self.assertIn("rtk: ok", self.stdout.getvalue())

    def test_safe_exists_swallows_errors(self):
        scheduler = mock.Mock()
        scheduler.exists.side_effect = self.inst.InstallError("x")
        self.assertFalse(self.inst._safe_exists(scheduler, self.job("rtk-daily")))


class MainFlowTests(InstallerUnit):
    def main(self, *args):
        with redirect_stderr(StringIO()) as err:
            code = self.inst.main([*args, "--data-dir", str(self.data)])
        return code, err.getvalue()

    def test_package_for_another_platform_aborts(self):
        self.patch(self.inst, "release_manifest", return_value={"platform": "plan9", "files": []})
        code, err = self.main()
        self.assertEqual(code, 2)
        self.assertIn("fuer plan9", err)

    def test_too_old_component_aborts_before_writing(self):
        self.patch(self.inst, "_check_requirements", return_value=(None, None, True))
        row = self.inst.VersionRow("Python", "ja", "3.11", "3.9.0", self.inst.TOO_OLD)
        self.patch(self.inst, "evaluate", return_value=[row])
        code, err = self.main("--scheduler", "cron")
        self.assertEqual(code, 2)
        self.assertIn("Eine Komponente passt nicht", err)
        self.assertFalse(self.data.exists())

    def test_release_demo_dry_run_walks_every_release_step(self):
        self.platform("linux")
        self.patch(self.inst, "release_manifest",
                   return_value={"platform": "linux", "files": ["app.py"]})
        self.patch(self.inst, "_check_requirements", return_value=(None, None, True))
        self.patch(self.inst, "console_python", return_value=["/p"])
        app = self.tmp / "app"
        code, err = self.main("--dry-run", "--scheduler", "cron", "--app-dir", str(app))
        self.assertEqual(code, 0, err)
        text = self.stdout.getvalue()
        for expected in (f"Anwendung nach {app}", "Demo-Daten erzeugen",
                         f"Startskript anlegen: {app / 'start-dashboard.sh'}",
                         "Exportjobs werden im Demo-Modus uebersprungen"):
            self.assertIn(expected, text)
        self.assertFalse(app.exists())
        self.assertFalse(self.data.exists())

    def test_remove_jobs_on_linux_cleans_systemd_and_cron(self):
        self.platform("linux")
        self.patch(self.inst.Systemd, "available", return_value=True)
        self.patch(self.inst.shutil, "which", return_value="/usr/bin/crontab")
        self.answers[("crontab", "-l")] = done(1, stderr="no crontab for u")
        code, _ = self.main("--remove-jobs", "--dry-run")
        self.assertEqual(code, 0)
        text = self.stdout.getvalue()
        self.assertIn("systemd-Timer entfernen (Praefix token-usage-dashboard)", text)
        self.assertIn("cron-Eintraege entfernen", text)
        self.assertIn("Trockenlauf beendet", text)
        self.assertEqual(self.called("crontab", "-"), [])

    def test_remove_jobs_on_windows_queries_schtasks(self):
        self.platform("windows")
        code, _ = self.main("--remove-jobs")
        self.assertEqual(code, 0)
        self.assertIn("Aufgabenplanung entfernen (Praefix Token-Usage-Dashboard)",
                      self.stdout.getvalue())
        self.assertEqual(len(self.called("schtasks", "/Query")), 4)
        self.assertEqual(self.called("schtasks", "/Delete"), [])


if __name__ == "__main__":
    unittest.main()
