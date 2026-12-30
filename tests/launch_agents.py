# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""macOS announces a background item as newly added whenever its program's file changes, as an upgrade or a commit to one
of our scripts does. Each launch agent here starts from a program that comes with macOS."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import cast, final

REPOSITORY = Path(__file__).resolve().parents[1]
MACOS_PROGRAMS = ("/bin/", "/usr/bin/")
PRUNE_CACHE_STUBS = r"""
brew() { return 0; }
uv() { return 0; }
xcrun() { return 1; }
rustup() { return 0; }
getconf() { printf '%s/\n' "$HOME/temp"; }
rm() { printf '%s\n' "${@: -1}" >> "$HOME/removals"; }
stat() {
  [[ "$#" == 3 && "$1" == -f && "$2" == %m ]] || return 1
  cat "$3"
}
lsof() {
  case "${@: -1}" in
    */busy.code_sign_clone/*|*/2.1.3)
      printf 'COMMAND PID\n'
      return 0
      ;;
    */failed.code_sign_clone/*)
      printf 'lsof: WARNING: cannot inspect directory\n' >&2
      printf 'lsof: no file use located: %s\n' "${@: -1}" >&2
      return 1
      ;;
    */idle.code_sign_clone/*|*/versions/*)
      printf 'lsof: no file use located: %s\n' "${@: -1}" >&2
      return 1
      ;;
    *) return 1 ;;
  esac
}
"""


@final
class LaunchAgentTest(unittest.TestCase):
    def test_daily_sync_catches_up_after_sleep(self) -> None:
        path = REPOSITORY / "LaunchAgents/com.tylerlaprade.sync-dotfiles.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        schedule = cast("dict[str, int]", job["StartCalendarInterval"])
        self.assertEqual(set(schedule), {"Hour", "Minute"})
        self.assertNotIn("StartInterval", job)

    def test_weekly_cleanup_catches_up_without_running_at_load(self) -> None:
        for name, minute in (("prune-caches", 0), ("cargo-sweep", 15)):
            with self.subTest(name=name):
                path = REPOSITORY / f"LaunchAgents/com.tylerlaprade.{name}.plist"
                job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
                self.assertEqual(
                    job.get("StartCalendarInterval"),
                    {"Weekday": 0, "Hour": 5, "Minute": minute},
                )
                self.assertNotIn("StartInterval", job)
                self.assertNotIn("RunAtLoad", job)

                arguments = cast("list[str]", job["ProgramArguments"])
                self.assertEqual(
                    arguments[-1],
                    'exec /usr/sbin/taskpolicy -b /usr/bin/lockf -k "$HOME/.local/state/weekly-cleanup.lock" '
                    f'"$HOME/.local/share/dotfiles/current/scripts/sync/{name}.sh"',
                )

    @unittest.skipUnless(sys.platform == "darwin", "macOS taskpolicy")
    def test_both_weekly_jobs_run_in_background_and_take_turns(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (home / ".local/state").mkdir(parents=True)
        scripts = home / ".local/share/dotfiles/current/scripts/sync"
        scripts.mkdir(parents=True)
        for name in ("prune-caches", "cargo-sweep"):
            path = REPOSITORY / f"LaunchAgents/com.tylerlaprade.{name}.plist"
            job = cast("dict[str,object]", plistlib.loads(path.read_bytes()))
            arguments = cast("list[str]", job["ProgramArguments"])
            stub = scripts / f"{name}.sh"
            stub.write_text(
                "#!/opt/homebrew/bin/python3\n"
                "import os, subprocess\n"
                "from pathlib import Path\n"
                "lock = Path.home() / '.local/state/weekly-cleanup.lock'\n"
                "probe = subprocess.run(['/usr/bin/lockf', '-k', '-t', '0', lock, '/usr/bin/true'], check=False)\n"
                "print(os.getpriority(4, 0), probe.returncode)\n"
            )
            stub.chmod(0o755)
            result = subprocess.run(
                arguments,
                env={"HOME": str(home)},
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            self.assertEqual(result.stdout, f"1 {os.EX_TEMPFAIL}\n", name)

    def test_codex_reconnect_runs_unthrottled_on_an_overloaded_mac(self) -> None:
        path = REPOSITORY / "LaunchAgents/com.tylerlaprade.codex-reconnect.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        self.assertEqual(job.get("ProcessType"), "Interactive")

    def test_each_property_list_parses(self) -> None:
        for path in sorted(REPOSITORY.glob("Launch*/**/*.plist")):
            with self.subTest(path.relative_to(REPOSITORY).as_posix()):
                job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
                self.assertIn("Label", job)

    def test_each_job_starts_from_a_program_that_comes_with_macos(self) -> None:
        for path in sorted((REPOSITORY / "LaunchAgents").rglob("*.plist")):
            with self.subTest(path.relative_to(REPOSITORY).as_posix()):
                job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
                arguments = cast("list[str]", job.get("ProgramArguments", []))
                program = cast("str", job.get("Program", arguments[0]))
                self.assertTrue(program.startswith(MACOS_PROGRAMS), program)

    def test_the_nightly_check_runs_at_full_speed_for_its_timed_tests(self) -> None:
        path = REPOSITORY / "LaunchAgents/agent/games.queenspawn.nightly-check.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        self.assertEqual(job.get("ProcessType"), "Interactive")

    def test_the_nightly_check_may_open_the_files_its_server_tests_need(self) -> None:
        path = REPOSITORY / "LaunchAgents/agent/games.queenspawn.nightly-check.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        limits = cast("dict[str, int]", job.get("SoftResourceLimits", {}))
        self.assertGreaterEqual(limits.get("NumberOfFiles", 256), 10240)


@final
class PruneCachesTest(unittest.TestCase):
    def test_only_stale_and_confirmed_unused_caches_are_selected(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stubs = home / "stubs.sh"
        stubs.write_text(PRUNE_CACHE_STUBS)
        derived = home / "Library/Developer/Xcode/DerivedData"
        for name in ("stale", "recent", "shared"):
            project = derived / name
            project.mkdir(parents=True)
            if name != "shared":
                modified_at = 1 if name == "stale" else int(time.time())
                (project / "info.plist").write_text(str(modified_at))

        (home / "temp").mkdir()
        for name in ("idle", "busy", "failed", "silent"):
            (home / f"X/{name}.code_sign_clone/code_sign_clone.1").mkdir(parents=True)

        versions = home / ".local/share/claude/versions"
        versions.mkdir(parents=True)
        (versions / "bundles").mkdir()
        for name in ("2.1.2", "2.1.3", "2.1.4", "2.1.9", "2.1.10", "2.0.0.bak"):
            (versions / name).touch()
        (home / ".local/bin").mkdir()
        (home / ".local/bin/claude").symlink_to(versions / "2.1.4")

        result = subprocess.run(
            ["/bin/bash", str(REPOSITORY / "scripts/sync/prune-caches.sh")],
            env={**os.environ, "HOME": str(home), "BASH_ENV": str(stubs)},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        removed = (home / "removals").read_text().splitlines()
        self.assertEqual(
            [Path(path).resolve() for path in removed],
            [
                (derived / "stale").resolve(),
                (home / "X/idle.code_sign_clone/code_sign_clone.1").resolve(),
                (versions / "2.1.2").resolve(),
            ],
        )


if __name__ == "__main__":
    _ = unittest.main()
