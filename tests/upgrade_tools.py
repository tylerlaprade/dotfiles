from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

REPO = Path(__file__).resolve().parents[1]
UPGRADER = Path("scripts/sync/upgrade-tools.sh")
SHELL_GUARD = Path("scripts/setup/keep-shell-files.sh")


class UpgradeToolsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.bin = self.home / ".cargo/bin"
        self.bin.mkdir(parents=True)
        self.calls = self.home / "calls"
        self.brew_upgrade_status = self.home / "brew-upgrade-status"
        self.fixture = self.home / "fixture"
        for script in (UPGRADER, SHELL_GUARD):
            copy = self.fixture / script
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / script, copy)
        (self.fixture / "scripts/bin").mkdir()
        self.executable(
            self.fixture / "scripts/bin/heavy",
            """[[ ${1-} == --alone ]] && shift
[[ ${1-} == --pending ]] && shift
exec "$@"
""",
        )
        self.executable(self.fixture / "scripts/sync/trust-brew-taps.sh", "exit 0\n")
        self.executable(
            self.fixture / "scripts/setup/install-settings-sync.sh",
            """printf 'install-settings-sync\\n' >> "$HOME/calls"
""",
        )
        self.executable(
            self.fixture / "scripts/sync/run-in-settings-sync-app.sh",
            """printf 'app %s\\n' "$*" >> "$HOME/calls"
[[ ${1-} == exec ]] || exit 97
shift
exec "$@"
""",
        )
        self.app = (
            self.home
            / "Applications/Dotfiles Settings Sync.app/Contents/MacOS/DotfilesSettingsSync"
        )
        self.shell_env = self.home / "bash-env"
        self.shell_env.write_text(
            """export() {
    case ${1-} in
        PATH=*) builtin export PATH="$HOME/.cargo/bin:/usr/bin:/bin" ;;
        *) builtin export "$@" ;;
    esac
}
"""
        )
        self.executable(self.bin / "cargo-install-update", "exit 90\n")
        self.executable(
            self.bin / "cargo",
            """printf 'cargo %s\\n' "$*" >> "$HOME/calls"
[[ $# -eq 3 && $1 == install-update && $2 == --all && $3 == --git ]] || exit 91
[[ -f "$HOME/rebuild" ]] || exit 0
test -x "$HOME/.cargo/bin/session-guard" && test -x "$HOME/.cargo/bin/cw" || exit 92
printf '\\nrebuilt=1\\n' >> "$HOME/.cargo/bin/session-guard"
printf '\\nrebuilt=1\\n' >> "$HOME/.cargo/bin/cw"
""",
        )
        self.session_guard = self.bin / "session-guard"
        self.executable(
            self.session_guard,
            """printf 'session-guard %s\\n' "$*" >> "$HOME/calls"
[[ $# -eq 1 && $1 == install-hooks ]] || exit 93
/usr/bin/grep -qx 'signed=1' "$0"
""",
        )
        self.cw = self.bin / "cw"
        self.executable(self.cw, "exit 94\n")
        self.executable(
            self.bin / "codesign",
            """printf 'codesign %s\\n' "$*" >> "$HOME/calls"
[[ $# -eq 6 && $1 == --force && $2 == --sign && $3 == 'Developer ID Application' &&
    $4 == --identifier && $5 == com.tylerlaprade.session-guard &&
    $6 == "$HOME/.cargo/bin/session-guard.signed" ]] || exit 95
/usr/bin/grep -qx 'rebuilt=1' "$6" || exit 96
printf 'signed=1\\n' >> "$6"
echo "$6: replacing existing signature" >&2
""",
        )

    def executable(self, path: Path, body: str) -> None:
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def run_upgrade(self) -> subprocess.CompletedProcess[str]:
        self.calls.write_text("")
        return subprocess.run(
            ["/bin/bash", str(self.fixture / UPGRADER)],
            env={"HOME": str(self.home), "BASH_ENV": str(self.shell_env)},
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )

    def upgrade(self) -> list[str]:
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(run.stderr, "")
        return self.calls.read_text().splitlines()

    def install_brew(self) -> None:
        self.executable(
            self.bin / "brew",
            """printf 'brew %s\\n' "$*" >> "$HOME/calls"
[[ $1 != upgrade || ${HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS-} == 1 ]] || exit 98
[[ ${1-} == upgrade ]] && echo 'Error: chatgpt: Download failed' >&2 && exit "$(cat "$HOME/brew-upgrade-status")"
exit 0
""",
        )
        self.brew_upgrade_status.write_text("0")

    def install_app(self) -> None:
        self.app.parent.mkdir(parents=True)
        self.executable(self.app, "exit 0\n")

    def test_git_upgrade_rebuilds_installed_tools_and_refreshes_signed_session_guard(
        self,
    ) -> None:
        rebuild = self.home / "rebuild"
        rebuild.touch()
        self.assertEqual(
            self.upgrade(),
            [
                "cargo install-update --all --git",
                (
                    "codesign --force --sign Developer ID Application "
                    f"--identifier com.tylerlaprade.session-guard {self.session_guard}.signed"
                ),
                "session-guard install-hooks",
            ],
        )
        self.assertIn("rebuilt=1\n", self.cw.read_text())
        self.assertTrue(self.session_guard.read_text().endswith("signed=1\n"))
        self.assertFalse(self.session_guard.with_suffix(".signed").exists())

        rebuild.unlink()
        signed = self.session_guard.stat()
        self.assertEqual(self.upgrade(), ["cargo install-update --all --git"])
        unchanged = self.session_guard.stat()
        self.assertEqual(
            (unchanged.st_ino, unchanged.st_mtime_ns, unchanged.st_size),
            (signed.st_ino, signed.st_mtime_ns, signed.st_size),
        )

    def test_homebrew_upgrade_runs_inside_the_settings_sync_app_through_heavy(
        self,
    ) -> None:
        self.install_brew()
        self.install_app()
        heavy = self.fixture / "scripts/bin/heavy"
        keep = self.fixture / SHELL_GUARD
        launcher = (
            f"{self.fixture}/scripts/sync/run-in-settings-sync-app.sh exec /usr/bin/env "
            f"PATH={self.bin}:/usr/bin:/bin NONINTERACTIVE=1"
        )
        self.assertEqual(
            self.upgrade(),
            [
                "brew update --quiet",
                "install-settings-sync",
                (
                    f"app exec /usr/bin/env PATH={self.bin}:/usr/bin:/bin NONINTERACTIVE=1 "
                    f"HEAVY_PENDING_LAUNCHER={launcher}  "
                    f"{heavy} --alone --pending {keep} Homebrew packages "
                    "env HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS=1 "
                    "brew upgrade --yes --no-quit"
                ),
                "brew upgrade --yes --no-quit",
                "cargo install-update --all --git",
            ],
        )

    def test_homebrew_upgrade_without_the_app_runs_directly(self) -> None:
        self.install_brew()
        self.assertEqual(
            self.upgrade(),
            [
                "brew update --quiet",
                "brew upgrade --yes --no-quit",
                "cargo install-update --all --git",
            ],
        )

    def test_failed_homebrew_upgrade_in_the_app_reaches_the_failure_report(
        self,
    ) -> None:
        self.install_brew()
        self.install_app()
        self.brew_upgrade_status.write_text("3")
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertEqual(
            run.stderr.splitlines()[-2:],
            [
                "  Homebrew packages: brew upgrade --yes --no-quit",
                "    Error: chatgpt: Download failed",
            ],
        )

    def test_a_failed_updater_is_reported_with_its_own_last_lines(self) -> None:
        self.executable(
            self.bin / "opencode",
            "printf 'Upgrading\\rUpgrading.\\nThe OpenCode installer failed\\n\\n'\nexit 4\n",
        )
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertEqual(
            run.stderr.splitlines(),
            [
                "These upgrades failed, each shown with its last lines:",
                "  OpenCode: opencode upgrade",
                "    Upgrading",
                "    Upgrading.",
                "    The OpenCode installer failed",
            ],
        )

    def test_pending_homebrew_upgrade_in_the_app_is_not_a_failure(self) -> None:
        self.install_brew()
        self.install_app()
        self.brew_upgrade_status.write_text("75")
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(run.stderr, "")
