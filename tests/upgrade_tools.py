from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

REPO = Path(__file__).resolve().parents[1]
UPGRADER = Path("scripts/sync/upgrade-tools.sh")
PACKAGE_UPGRADER = Path("scripts/sync/upgrade-homebrew-packages.sh")
INSTALLER = Path("scripts/bin/install-session-guard")
SHELL_GUARD = Path("scripts/setup/keep-shell-files.sh")
OUTDATED_APPS = "brew outdated --cask --greedy-auto-updates --quiet"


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
        for script in (UPGRADER, PACKAGE_UPGRADER, SHELL_GUARD, INSTALLER):
            copy = self.fixture / script
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / script, copy)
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
case "$*" in
    "install-update --version" | "install-update --all") test ! -f "$HOME/broken"; exit ;;
    "binstall --force -y cargo-update") mv "$HOME/broken" "$HOME/repaired"; exit ;;
    "install-update --git other") echo "other  abc  git error: unavailable  No"; exit 0 ;;
    "install --list") cat "$HOME/installed"; exit ;;
    "install --git https://github.com/tylerlaprade/"*) ;;
    *) exit 91 ;;
esac
cat >/dev/null
[[ ${CARGO_NET_GIT_FETCH_WITH_CLI-} == true ]] || exit 89
[[ -f "$HOME/rebuild" ]] || exit 0
tool="$HOME/.cargo/bin/${3##*/}"
test -x "$tool" || exit 92
sed -i '' '/^signed=1$/d' "$tool"
printf '\\nrebuilt=1\\n' >> "$tool"
""",
        )
        self.installed = self.home / "installed"
        self.installed.write_text(
            "session-guard v0.1.0 (https://github.com/tylerlaprade/session-guard#ff74eb33):\n"
        )
        self.cargo_calls = [
            "cargo install-update --version",
            "cargo install-update --all",
            "cargo install --list",
            "cargo install --git https://github.com/tylerlaprade/session-guard",
        ]
        self.session_guard = self.bin / "session-guard"
        self.executable(
            self.session_guard,
            """printf 'session-guard %s\\n' "$*" >> "$HOME/calls"
[[ $# -eq 1 && $1 == install-hooks ]] || exit 93
[[ -e "$HOME/new-mac" ]] || /usr/bin/grep -qx 'signed=1' "$0"
""",
        )
        with self.session_guard.open("a") as stream:
            _ = stream.write("signed=1\n")
        self.executable(
            self.bin / "codesign",
            """if [[ $1 == --verify ]]; then
    [[ $2 == *com.tylerlaprade.session-guard* && $2 == *X3DWQG862J* ]] || exit 97
    /usr/bin/grep -qx 'signed=1' "$3"
    exit
fi
printf 'codesign %s\\n' "${*:1:5}" >> "$HOME/calls"
[[ $# -eq 6 && $1 == --force && $2 == --sign && $3 == 'Developer ID Application' &&
    $4 == --identifier && $5 == com.tylerlaprade.session-guard &&
    $6 == "$HOME/.cargo/bin/session-guard."* ]] || exit 95
/usr/bin/grep -qx 'rebuilt=1' "$6" || exit 96
printf 'signed=1\\n' >> "$6"
echo "$6: replacing existing signature" >&2
""",
        )

        self.executable(
            self.bin / "security",
            """[[ "$*" == "find-identity -v -p codesigning" ]] || exit 92
[[ -e "$HOME/new-mac" ]] || echo '  1) ABC "Developer ID Application: Test (TEAM123456)"'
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
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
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
[[ $* != "upgrade --yes --no-quit" || ${HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS-} == 1 ]] || exit 98
[[ $1 == outdated ]] && { [[ ! -f "$HOME/outdated" ]] || cat "$HOME/outdated"; exit; }
[[ $1 == info ]] && { cat "$HOME/casks.json"; exit; }
[[ $1 == fetch && -f "$HOME/opens-during-fetch" ]] && mv "$HOME/opens-during-fetch" "$HOME/running"
[[ $* == "upgrade --yes --no-quit" ]] && echo 'Error: chatgpt: Download failed' >&2 && exit "$(cat "$HOME/brew-upgrade-status")"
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
                *self.cargo_calls,
                "codesign --force --sign Developer ID Application --identifier com.tylerlaprade.session-guard",
                "session-guard install-hooks",
            ],
        )
        self.assertTrue(self.session_guard.read_text().endswith("signed=1\n"))
        self.assertEqual(list(self.bin.glob("session-guard.*")), [])

        rebuild.unlink()
        signed = self.session_guard.stat()
        self.assertEqual(self.upgrade(), self.cargo_calls)
        unchanged = self.session_guard.stat()
        self.assertEqual(
            (unchanged.st_ino, unchanged.st_mtime_ns, unchanged.st_size),
            (signed.st_ino, signed.st_mtime_ns, signed.st_size),
        )

    def test_a_new_mac_without_the_identity_signs_session_guard_once_it_arrives(
        self,
    ) -> None:
        new_mac = self.home / "new-mac"
        rebuild = self.home / "rebuild"
        new_mac.touch()
        rebuild.touch()
        hooks = "session-guard install-hooks"
        self.assertEqual(self.upgrade(), [*self.cargo_calls, hooks])
        self.assertFalse(self.session_guard.read_text().endswith("signed=1\n"))

        new_mac.unlink()
        rebuild.unlink()
        self.assertIn(hooks, self.upgrade())
        self.assertTrue(self.session_guard.read_text().endswith("signed=1\n"))

    def test_unlaunchable_cargo_updater_is_reinstalled_before_use(self) -> None:
        (self.home / "broken").touch()
        self.assertEqual(
            self.upgrade(),
            [
                self.cargo_calls[0],
                "cargo binstall --force -y cargo-update",
                *self.cargo_calls[1:],
            ],
        )
        self.assertEqual(self.upgrade(), self.cargo_calls)

    def test_path_and_missing_tools_stay_out_of_git_updates(self) -> None:
        self.installed.write_text("session-guard v0.1.0 (/workspace/session-guard):\n")
        self.assertEqual(self.upgrade(), self.cargo_calls[:3])

    def test_other_git_installs_keep_their_sources_and_report_lookup_failures(
        self,
    ) -> None:
        self.installed.write_text(
            "other v1.0.0 (https://example.org/other?branch=dev#abcdef12):\n"
        )
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("other  abc  git error: unavailable", run.stderr)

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
                    f"{self.fixture / PACKAGE_UPGRADER}"
                ),
                "brew upgrade --yes --no-quit",
                OUTDATED_APPS,
                *self.cargo_calls,
            ],
        )

    def install_outdated_apps(self) -> None:
        self.install_brew()
        self.executable(
            self.bin / "pgrep",
            """[[ -f "$HOME/running" ]] && /usr/bin/grep -qE -- "${!#}" "$HOME/running"
""",
        )
        casks: list[dict[str, object]] = []
        for token in ("closed", "open"):
            app = self.home / f"Applications/{token}.app"
            (app / "Contents").mkdir(parents=True)
            with (app / "Contents/Info.plist").open("wb") as stream:
                plistlib.dump({"CFBundleIdentifier": f"org.test.{token}"}, stream)
            casks.append(
                {
                    "token": token,
                    "auto_updates": True,
                    "artifacts": [{"app": [app.name], "target": str(app)}],
                }
            )
        casks.extend(
            [
                {
                    "token": "other-account",
                    "auto_updates": True,
                    "artifacts": [{"app": ["sh"], "target": "/bin/sh"}],
                },
                {
                    "token": "needs-password",
                    "auto_updates": True,
                    "artifacts": [{"pkg": ["needs-password.pkg"]}],
                },
            ]
        )
        (self.home / "casks.json").write_text(json.dumps({"casks": casks}))
        (self.home / "outdated").write_text(
            "closed\nopen\nother-account\nneeds-password\n"
        )
        (self.home / "running").write_text(
            f"{self.home}/Applications/open.app/Contents/MacOS/open\n"
        )

    def test_only_closed_self_updating_apps_of_this_account_are_upgraded(self) -> None:
        self.install_outdated_apps()
        self.assertEqual(
            self.upgrade(),
            [
                "brew update --quiet",
                "brew upgrade --yes --no-quit",
                OUTDATED_APPS,
                "brew info --cask --json=v2 --installed",
                "brew fetch --cask closed",
                "brew upgrade --cask --yes --no-quit closed",
                *self.cargo_calls,
            ],
        )

    def test_an_app_opened_or_updating_itself_after_the_download_is_left_alone(
        self,
    ) -> None:
        for process in (
            f"{self.home}/Applications/closed.app/Contents/MacOS/closed",
            "/Library/Caches/org.test.closed/org.sparkle-project.Sparkle/Autoupdate",
        ):
            with self.subTest(process):
                shutil.rmtree(self.home / "Applications", ignore_errors=True)
                self.install_outdated_apps()
                open_app = (self.home / "running").read_text()
                (self.home / "opens-during-fetch").write_text(open_app + process)
                calls = self.upgrade()
                self.assertIn("brew fetch --cask closed", calls)
                self.assertNotIn("brew upgrade --cask --yes --no-quit closed", calls)

    def test_homebrew_upgrade_without_the_app_runs_directly(self) -> None:
        self.install_brew()
        self.assertEqual(
            self.upgrade(),
            [
                "brew update --quiet",
                "brew upgrade --yes --no-quit",
                OUTDATED_APPS,
                *self.cargo_calls,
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

    def test_grok_updates_before_its_default_model_is_checked(self) -> None:
        self.executable(
            self.bin / "grok", 'printf "grok %s\\n" "$*" >> "$HOME/calls"\n'
        )
        self.executable(
            self.fixture / "scripts/sync/latest-grok-model.py",
            'echo latest-grok-model >> "$HOME/calls"\n',
        )
        self.assertEqual(
            self.upgrade(), [*self.cargo_calls, "grok update", "latest-grok-model"]
        )

    def test_pending_homebrew_upgrade_in_the_app_is_not_a_failure(self) -> None:
        self.install_brew()
        self.install_app()
        self.brew_upgrade_status.write_text("75")
        run = self.run_upgrade()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(run.stderr, "")
