# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning according to [SemVer](https://semver.org/).

## [Unreleased]

### Added

- The period filter offers "Last 3 months", "Last 6 months" and "Last 9
  months". They count calendar months including the current one and end
  today.
- `default_period` in the new `[dashboard]` section of `config.toml` sets
  the period shown on start: `all` (default), `last3`, `last6` or `last9`.
  A `period=` in the address takes precedence, so reloading the page keeps
  the period you chose; an address without a valid `period=` falls back
  to `default_period`. An invalid `default_period` is replaced by `all`
  with a note at startup.

### Fixed

- The daily export no longer fails on the 1st of a month just because
  ccusage has no records for the new month yet. A target that does not
  exist yet and gets an empty export is not created; the run succeeds, the
  log shows `LEER`, the status names the target `empty` and the dashboard
  shows an info instead of the warning `check.export.last_failed`. An
  empty export over an existing file is still rejected. Existing
  installations get the fix with `./install.sh --force` (`install.cmd
  --force` on Windows).
- The agent split chart in the overview now follows the measure switch.
  Before, switching between cost and tokens redrew every other chart but
  left the agent split on the old measure, with the old axis label, until
  the next filter change reloaded the metrics. The chart is now redrawn
  together with the other charts, also on a colour scheme change and when
  returning to the overview tab.
- A value for `open_browser` in `config.toml` that is not `true` or `false`
  is no longer converted silently. Before, a quoted value such as
  `"false"` counted as yes without a word, because every non-empty text
  did. Such a value is now treated like an invalid `port`: the dashboard
  uses the default `true` and names the setting in a note at startup. To
  keep the browser closed, write `open_browser = false` without quotes.
- An entry in a `sessions/` or `blocks/` week file that is not a JSON
  object is now reported as an error in the status details. Before, such
  an entry was skipped without a message, so a damaged export looked
  complete while sessions or blocks were missing. The message names the
  file and the position of the entry
  (`source.sessions.entry_not_an_object`,
  `source.blocks.entry_not_an_object`).

## [1.2.0] - 2026-11-01

### Added

- The footer shows the running version: a release plainly, a clone with the
  short commit hash. `/api/data` carries it as `app`. The number comes from
  `CHANGELOG.md` alone; the commit is read from `.git` without calling the
  git program.
- On Windows the installer adds a start menu link `Token-Usage-Dashboard`
  for the current user. From a release it starts `start-dashboard.cmd`,
  from a clone `py -3 app.py`. `--no-shortcut` skips it; a failure is
  reported as a note.

### Changed

- The projects tab groups Git worktrees under their repository. Keys from
  `<repo>/.claude/worktrees/`, `<repo>/.worktrees/` and `<repo>-worktrees/`
  count towards the repository, but only if the repository itself appears
  in the data; otherwise the key stays a project of its own. KPIs, the
  stacked daily series and the table count repositories, totals are
  unchanged.
- A repository row with worktrees expands to the main checkout, the ten
  most expensive worktrees and one row for the rest. `/api/projects`
  carries these as `children`; project rows gain `repo`, `repoLabel` and
  `worktreeLabel`. The sessions tab still lists raw project keys.

### Fixed

- The last day of a month no longer goes missing. Once Claude Code had
  deleted older JSONL files, the export of the completed month was smaller
  than the archive and was discarded as a whole, including the activity
  after the last daily run of the month. The export is now merged into the
  archive day by day; the larger value of a day wins, days only in the
  archive stay. The fix takes effect after `install.py --force`.
- The date range for "all months" and the start of a custom range begin
  at the first exported day instead of a fixed 01.05.2026. Before the
  first export the range starts today.

## [1.1.0] - 2026-10-10

### Added

- The installer checks the minimum versions of Python, Node.js, `ccusage`,
  `rtk` and macOS, prints a version table and aborts with exit code 2 before
  it writes anything if a needed component is missing or too old.
- Support for Linux and Windows besides macOS: the export chain, the
  installer and the scheduled jobs run on all three systems.
- `install.py`, a cross-platform installer from the standard library. It
  sets up the jobs with launchd (macOS), systemd user timers with
  `Persistent=true` or, as a fallback, cron (Linux), and the Windows Task
  Scheduler (`StartWhenAvailable`, `pyw -3` or `pythonw.exe`). New options
  `--with-jobs`, `--no-jobs`, `--remove-jobs`, `--scheduler` and `--app-dir`.
- `install.cmd`, the starter for Windows.
- Release ZIPs per system. Installed
  from an unpacked release, `install.py` copies the application to a
  per-user directory, sets up the jobs by default, keeps an existing
  `config.toml` and writes `start-dashboard.sh` or `start-dashboard.cmd`.
  A ZIP for another system is refused.
- Options `--data-dir`, `--lookback-days`, `--ccusage-bin` and `--rtk-bin`
  for the export scripts, because `cmd.exe`, PowerShell and the Task
  Scheduler cannot put a variable in front of a command; the variable
  `CCUSAGE_SEARCH_DIRS`.
- `runtime` in `/api/data` with the interpreter of the server and whether it
  runs on Windows.
- A first export run at the end of the installation, so the dashboard has
  data before the first night (`--no-first-export` skips it).

### Changed

- The export chain is Python: `export/ccusage-export.py` (modes `daily`,
  `weekly`, `monthly`) and `export/rtk-export.py` with the shared module
  `export/exportlib.py`. Regression rules, logs, status files and
  environment variables are unchanged.
- `install.sh` is now a thin starter that finds Python 3.11+ and calls
  `install.py`. `--with-launchagents` remains as an alias of `--with-jobs`.
- The jobs carry the absolute paths of the interpreter, `ccusage` and `rtk`
  the installer found, so a job decides exactly as the installer did. `rtk`
  no longer has to be reachable through launchd's default `PATH`.
- The default data directory follows the platform: macOS
  `~/Library/Application Support/Claude-Code-Usage`, Linux
  `${XDG_DATA_HOME:-~/.local/share}/claude-code-usage`, Windows
  `%LOCALAPPDATA%\Claude-Code-Usage`. `config.toml` stores the path as an
  escaped TOML string.
- `RTK_SEARCH_DIRS` and `CCUSAGE_SEARCH_DIRS` are separated by the platform's
  path separator (colon, semicolon on Windows); the fixed search
  directories depend on the platform.
- The call that closes a weekly export gap names the interpreter and the
  options instead of environment variables, and is written for PowerShell
  on Windows.
- Copies of the old shell scripts in `<data>/bin` are reported as obsolete,
  not deleted.

### Removed

- `export/ccusage-export.sh`, `export/rtk-export.sh` and the launchd
  templates under `export/launchd/`.

## [1.0.0] - 2026-09-14

- First Release