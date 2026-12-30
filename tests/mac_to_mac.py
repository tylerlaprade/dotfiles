# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs carry-keys-and-settings.sh and restore.sh between two throwaway home folders."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
SETUP_SCRIPTS = REPOSITORY / "scripts/setup"
FILES_WHOSE_NAME_MATTERS = {
    "Keys/AuthKey_TEST.p8": "app store key",
    ".ssh/config": "ssh settings",
    ".gnupg/pubring.kbx": "public keys",
    ".gnupg/private-keys-v1.d/one.key": "private key",
    ".config/screenbuddy/AuthKey_TEST.p8": "screenbuddy key",
    "Library/Fonts/Font.ttf": "font",
}


def carried_sources(carry_script: str) -> list[str]:
    loops = {
        loop.group(1): loop.group(2).split()
        for loop in re.finditer(
            r"^for (\w+) in ([^;]+); do$", carry_script, re.MULTILINE
        )
    }
    sources: list[str] = []
    for call in re.finditer(r'^\s*carry "([^"]+)"', carry_script, re.MULTILINE):
        argument = call.group(1)
        source = argument.removeprefix("$HOME/")
        if source == argument:
            raise ValueError(f"the script no longer carries {argument} from $HOME")
        if source.startswith("$"):
            sources += loops[source.removeprefix("$")]
        else:
            sources.append(source)
    return sources


def folders_put_back(restore_script: str) -> set[str]:
    return {
        folder.group(1)
        for folder in re.finditer(
            r'^put_back (?:"[^"]+"|\S+) "\$HOME/([^"]+)"$',
            restore_script,
            re.MULTILINE,
        )
    }


def carried_files() -> dict[str, str]:
    folders = folders_put_back((SETUP_SCRIPTS / "restore.sh").read_text())
    files = dict(FILES_WHOSE_NAME_MATTERS)
    for source in carried_sources(
        (SETUP_SCRIPTS / "carry-keys-and-settings.sh").read_text()
    ):
        if any(
            name == source or name.startswith(f"{source}/")
            for name in FILES_WHOSE_NAME_MATTERS
        ):
            continue
        path = f"{source}/probe" if source in folders else source
        files[path] = f"carried {source}"
    return files


CARRIED = carried_files()
IN_EVERY_OLD_HOME = (
    "Keys/AuthKey_TEST.p8",
    ".ssh/config",
    ".gnupg/pubring.kbx",
    ".gnupg/private-keys-v1.d/one.key",
    ".config/gh/hosts.yml",
    ".zsh_history",
    "Library/Fonts/Font.ttf",
)
CLAUDE_CONFIG_CHOICES: dict[str, object] = {
    "respectGitignore": False,
    "claudeInChromeDefaultEnabled": True,
    "externalEditorContext": True,
}
OLD_CLAUDE_ACCOUNT: dict[str, object] = {
    "oauthAccount": {"emailAddress": "old-account@example.com"},
    "userID": "old-user-id",
    "machineID": "old-machine-id",
    "projects": {"/Users/old/Code/app": {"hasTrustDialogAccepted": True}},
}
NEW_CLAUDE_CONFIG: dict[str, object] = {
    "oauthAccount": {"emailAddress": "new-account@example.com"},
    "userID": "new-user-id",
    "machineID": "new-machine-id",
    "respectGitignore": True,
    "theme": "light",
}
IDENTITY = "Developer ID Application: Test (TEAM123456)"
FAKE_SECURITY = f"""keychain="$HOME/Library/Keychains"
command=$1
shift
option() {{
  local wanted=$1
  shift
  while [[ $# -gt 1 ]]; do [[ $1 == "$wanted" ]] && echo "$2"; shift; done
}}
case "$command" in
  find-identity)
    if [[ -e "$keychain/identity" && ! -e "$keychain/untrusted" ]]; then echo '  1) 0123456789ABCDEF0123456789ABCDEF01234567 "{IDENTITY}"'; fi
    ;;
  find-certificate)
    if [[ -e "$keychain/authority.pem" ]]; then cat "$keychain/authority.pem"; fi
    ;;
  export)
    if [[ -e "$keychain/refuse" ]]; then exit 1; fi
    passphrase=$(option -P "$@")
    echo "identity locked with $passphrase" >"$(option -o "$@")"
    ;;
  import)
    passphrase=$(option -P "$@")
    case "$1" in
      */identities.p12) [[ $(<"$1") == "identity locked with $passphrase" ]] || exit 1 ;;
      */authorities.p12) /usr/bin/openssl pkcs12 -in "$1" -nokeys -passin "pass:$passphrase" >/dev/null 2>&1 || exit 1 ;;
      *) exit 2 ;;
    esac
    mkdir -p "$keychain"
    if [[ $1 == */identities.p12 ]]; then touch "$keychain/identity"; fi
    echo "import ${{1##*/}}" >>"$keychain/calls"
    ;;
  set-key-partition-list)
    echo "codesign may use the keys" >>"$keychain/calls"
    ;;
  *) exit 2 ;;
esac"""
FAKE_GPG = """[[ -e "$HOME/gpg-lost-its-keys" ]] && exit 0
for key in "$HOME"/.gnupg/private-keys-v1.d/*.key; do
  name=${key##*/}
  [[ -e $key ]] && echo "fpr:::::::::${name%.key}:"
done
exit 0"""
FAKE_GIT = """echo "git $*" >>"$HOME/proofs"
case " $* " in
  *" ls-remote "*) if [[ -e "$HOME/github-refuses" ]]; then echo "git@ssh.github.com: Permission denied (publickey)." >&2; exit 128; fi ;;
  *" commit "*) if [[ -e "$HOME/gpg-cannot-sign" ]]; then echo "error: gpg failed to sign the data" >&2; exit 128; fi ;;
esac
exit 0"""
FAKE_CODESIGN = """echo "codesign $*" >>"$HOME/proofs"
if [[ -e "$HOME/Library/Keychains/no-partition-list" ]]; then echo "errSecInternalComponent" >&2; exit 1; fi"""
GITHUB_META = {"ssh_keys": ["ssh-ed25519 AAAAgithub", "ssh-rsa AAAAgithub"]}
GITHUB_OVER_HTTPS = "Host github.com\n    Hostname ssh.github.com\n    Port 443\n"
LEFT_BEHIND = (
    ".ssh/id_ed25519",
    ".ssh/known_hosts",
    ".gnupg/public-keys.d/pubring.db.lock",
    ".gnupg/public-keys.d/.#lk0x1.Old-Mac.1",
    ".codex/auth.json",
    ".codex/history.jsonl",
    ".codex/sessions/2026/11/25/rollout.jsonl",
    ".grok/auth.json",
    ".gemini/oauth_creds.json",
    "Code/app/src/main.rs",
    "Code/app/.env",
    "Code/reference/MANIFEST.json",
    ".config/screenbuddy/daemon.log",
    ".config/screenbuddy/device.json",
    "Documents/letter.txt",
    "Desktop/note.txt",
)


@final
class MacToMacTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.old = self.root / "old"
        self.new = self.root / "new"
        self.fakes = self.root / "fakes"
        self.setup = self.root / "dotfiles/scripts/setup"
        for folder in (self.old, self.new, self.fakes):
            folder.mkdir(parents=True)
        _ = shutil.copytree(SETUP_SCRIPTS, self.setup)
        _ = shutil.copytree(
            REPOSITORY / "scripts/bin", self.root / "dotfiles/scripts/bin"
        )
        (self.setup / "machines.conf").write_text("Host agent\n")
        subprocess.run(["git", "init", "-q", str(self.root / "dotfiles")], check=True)
        self.fake("scutil", "echo Host")
        self.fake("security", FAKE_SECURITY)
        self.fake("gpg", FAKE_GPG)
        self.fake("git", FAKE_GIT)
        self.fake("codesign", FAKE_CODESIGN)
        self.fake("gh", 'echo "gh $*" >>"$HOME/proofs"')
        self.fake("curl", f"echo '{json.dumps(GITHUB_META)}'")
        self.fake(
            "ssh",
            "login=''\n"
            'while [[ $1 == -* ]]; do [[ $1 == -l ]] && login="$2@"; [[ $1 == -[oOl] ]] && shift; shift; done\n'
            '[[ $login$1 == tyler@new ]] || { echo "ssh: no host $login$1" >&2; exit 255; }\n'
            "shift\n[[ $# -eq 0 ]] && exit 0\n"
            f'cd "{self.new}" && HOME="{self.new}" exec /bin/bash -c "$*"',
        )
        for path in IN_EVERY_OLD_HOME:
            self.write(self.old / path, CARRIED[path])

    def fill_the_old_home(self) -> None:
        for path, body in CARRIED.items():
            self.write(self.old / path, body)
        for path in LEFT_BEHIND:
            self.write(self.old / path, "left behind")
        self.write(
            self.old
            / f".claude/projects/{self.slug(self.old)}-Code-app/memory/MEMORY.md",
            "memory",
        )

    def fake(self, name: str, body: str) -> None:
        path = self.fakes / name
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def write(self, path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)

    def slug(self, home: Path) -> str:
        return str(home).replace("/", "-")

    def allow_app_command(self, home: Path) -> str:
        return f'prefix_rule(pattern=["{home}/Code/app/run"], decision="allow")\n'

    def run_script(
        self, home: Path, name: str, *arguments: str, answers: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.setup / name), *arguments],
            capture_output=True,
            text=True,
            check=False,
            input="".join(f"{answer}\n" for answer in answers),
            env={
                "PATH": f"{self.fakes}:/opt/homebrew/bin:/usr/bin:/bin",
                "HOME": str(home),
            },
        )

    def copy(self) -> None:
        result = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers="y"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_everything_lands_where_it_was(self) -> None:
        self.fill_the_old_home()
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for path, body in CARRIED.items():
            with self.subTest(path):
                self.assertEqual((self.new / path).read_text(), body)
        for path in LEFT_BEHIND:
            with self.subTest(path):
                self.assertFalse((self.new / path).exists())
        self.assertFalse((self.new / ".claude/projects").exists())
        self.assertFalse((self.new / "machine-backup").exists())

    def test_signing_identities_reach_the_new_keychain(self) -> None:
        keychain = self.old / "Library/Keychains"
        self.write(keychain / "identity", "")
        subprocess.run(
            [
                "/usr/bin/openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=Test Authority",
                "-keyout",
                "/dev/null",
                "-out",
                str(keychain / "authority.pem"),
            ],
            check=True,
            capture_output=True,
        )
        copied = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers="y"
        )
        self.assertEqual(copied.returncode, 0, copied.stdout + copied.stderr)
        self.assertIn(IDENTITY, copied.stdout)
        passphrase = (
            (self.new / "machine-backup/signing/passphrase").read_text().strip()
        )
        self.assertNotIn(passphrase, copied.stdout + copied.stderr)
        restored = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        self.assertNotIn(passphrase, restored.stdout + restored.stderr)
        calls = (self.new / "Library/Keychains/calls").read_text().splitlines()
        self.assertEqual(
            calls,
            [
                "import authorities.p12",
                "import identities.p12",
                "codesign may use the keys",
            ],
        )
        self.assertFalse((self.new / "machine-backup").exists())

    def test_an_identity_that_is_not_valid_keeps_the_copy(self) -> None:
        self.write(self.old / "Library/Keychains/identity", "")
        self.write(self.new / "Library/Keychains/untrusted", "")
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{IDENTITY} is not valid", result.stdout)
        self.assertTrue((self.new / "machine-backup/signing/identities.p12").exists())

    def test_a_missing_gpg_key_keeps_the_copy(self) -> None:
        self.write(self.new / "gpg-lost-its-keys", "")
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("GPG has no secret key one", result.stdout)
        self.assertTrue((self.new / "machine-backup").exists())

    def test_each_carried_thing_is_proven_to_work(self) -> None:
        self.write(self.old / "Library/Keychains/identity", "")
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for proof in (
            f"codesign signs with {IDENTITY}",
            "GitHub over SSH",
            "A GPG-signed commit",
            "The GitHub CLI's sign-in",
        ):
            self.assertIn(f"✓ {proof}", result.stdout)
        proofs = (self.new / "proofs").read_text()
        self.assertIn(f"--sign {IDENTITY}", proofs)
        self.assertIn(
            "git ls-remote git@github.com:tylerlaprade/dotfiles.git HEAD", proofs
        )
        self.assertIn("verify-commit HEAD", proofs)

    def test_a_carried_thing_that_does_not_work_is_named_after_everything_is_placed(
        self,
    ) -> None:
        for marker, proof, said in (
            ("github-refuses", "GitHub over SSH", "Permission denied (publickey)"),
            ("gpg-cannot-sign", "A GPG-signed commit", "gpg failed to sign the data"),
            (
                "Library/Keychains/no-partition-list",
                f"codesign signs with {IDENTITY}",
                "errSecInternalComponent",
            ),
        ):
            with self.subTest(proof):
                self.write(self.old / "Library/Keychains/identity", "")
                self.write(self.new / marker, "")
                self.copy()
                result = self.run_script(self.new, "restore.sh", answers="")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"✗ {proof}", result.stdout)
                self.assertIn(said, result.stdout)
                self.assertIn(
                    f"do not work yet; each one's output is above:\n  - {proof}",
                    result.stdout,
                )
                self.assertEqual(
                    (self.new / ".ssh/config").read_text(), CARRIED[".ssh/config"]
                )
                self.assertFalse((self.new / "machine-backup").exists())
                (self.new / marker).unlink()

    def test_a_mac_without_signing_identities_carries_none(self) -> None:
        self.copy()
        self.assertFalse((self.new / "machine-backup/signing").exists())
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.new / "Library/Keychains/calls").exists())

    def restore_from_an_old_home_of_only(self, *folders: str) -> str:
        shutil.rmtree(self.old)
        self.old.mkdir()
        for folder in folders:
            (self.old / folder).mkdir(parents=True)
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.new / "machine-backup").exists())
        return result.stdout

    def test_a_mac_with_nothing_to_carry_leaves_the_new_one_as_it_was(self) -> None:
        linked = self.new / ".gnupg/gpg.conf"
        linked.parent.mkdir()
        linked.symlink_to(self.root / "dotfiles/.gnupg/gpg.conf")
        said = self.restore_from_an_old_home_of_only()
        self.assertTrue(linked.is_symlink())
        self.assertIn(
            "--- Restoring histories ---\n    (not in the backup, skipping)\n", said
        )

    def test_folders_that_were_empty_arrive_empty(self) -> None:
        folders = {
            ".gnupg",
            *folders_put_back((SETUP_SCRIPTS / "restore.sh").read_text()),
        }
        _ = self.restore_from_an_old_home_of_only(*folders)
        for folder in folders:
            with self.subTest(folder):
                self.assertEqual(list((self.new / folder).iterdir()), [])

    def test_settings_already_on_the_new_mac_are_kept(self) -> None:
        self.write(
            self.old / ".codex/keybindings.json", CARRIED[".codex/keybindings.json"]
        )
        self.write(self.new / ".codex/keybindings.json", "bound here")
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (self.new / ".codex/keybindings.json").read_text(),
            CARRIED[".codex/keybindings.json"],
        )
        kept = [
            path.read_text()
            for path in (self.new / ".codex").glob("keybindings.json.pre-restore-*")
        ]
        self.assertEqual(kept, ["bound here"])

    def claude_config(self, home: Path) -> dict[str, object]:
        return cast(
            "dict[str, object]", json.loads((home / ".claude.json").read_text())
        )

    def write_claude_config(self, home: Path, config: dict[str, object]) -> None:
        self.write(home / ".claude.json", json.dumps(config, indent=2))

    def test_claude_config_choices_join_the_new_macs_own_file(self) -> None:
        self.write_claude_config(
            self.old, {**OLD_CLAUDE_ACCOUNT, **CLAUDE_CONFIG_CHOICES}
        )
        self.write_claude_config(self.new, NEW_CLAUDE_CONFIG)
        copied = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers="y"
        )
        self.assertEqual(copied.returncode, 0, copied.stdout + copied.stderr)
        carried = {
            path.name: path.read_bytes()
            for path in (self.new / "machine-backup").rglob("*")
            if path.is_file()
        }
        restored = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        self.assertEqual(
            self.claude_config(self.new),
            {**NEW_CLAUDE_CONFIG, **CLAUDE_CONFIG_CHOICES},
        )
        self.assertEqual(
            cast(
                "dict[str, object]", json.loads(carried["claude-config-choices.json"])
            ),
            CLAUDE_CONFIG_CHOICES,
        )
        for secret in ("old-account@example.com", "old-user-id", "old-machine-id"):
            with self.subTest(secret):
                self.assertNotIn(secret, copied.stdout + copied.stderr)
                self.assertNotIn(secret, restored.stdout + restored.stderr)
                for name, body in carried.items():
                    self.assertNotIn(secret.encode(), body, name)

    def test_claude_config_choices_start_a_new_macs_file(self) -> None:
        self.write_claude_config(
            self.old, {**OLD_CLAUDE_ACCOUNT, **CLAUDE_CONFIG_CHOICES}
        )
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.claude_config(self.new), CLAUDE_CONFIG_CHOICES)

    def test_a_claude_config_choice_never_made_is_not_carried(self) -> None:
        self.write_claude_config(
            self.old, {**OLD_CLAUDE_ACCOUNT, "respectGitignore": False}
        )
        self.write_claude_config(self.new, NEW_CLAUDE_CONFIG)
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.claude_config(self.new),
            {**NEW_CLAUDE_CONFIG, "respectGitignore": False},
        )

    def test_codex_allows_the_same_commands_in_the_new_home(self) -> None:
        self.write(
            self.old / ".codex/rules/default.rules", self.allow_app_command(self.old)
        )
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (self.new / ".codex/rules/default.rules").read_text(),
            self.allow_app_command(self.new),
        )

    def test_codex_settings_reach_a_new_mac_only_through_their_sync(self) -> None:
        self.write(self.old / ".codex/config.toml", 'model = "old"')
        self.write(self.new / ".codex/config.toml", 'model = "synced"')
        self.copy()
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (self.new / ".codex/config.toml").read_text(), 'model = "synced"'
        )
        installer = (REPOSITORY / "install.sh").read_text()
        self.assertIn("scripts/sync/sync-codex-settings.py", installer)

    def test_restoring_again_keeps_no_extra_copies(self) -> None:
        self.fill_the_old_home()
        self.write(
            self.old / ".codex/rules/default.rules", self.allow_app_command(self.old)
        )
        for _ in range(2):
            self.copy()
            result = self.run_script(self.new, "restore.sh", answers="")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(list(self.new.rglob("*.pre-restore-*")), [])

    def test_github_over_port_443_is_known_once(self) -> None:
        self.write(self.old / ".ssh/config", GITHUB_OVER_HTTPS)
        for _ in range(2):
            self.copy()
            result = self.run_script(self.new, "restore.sh", answers="")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (self.new / ".ssh/known_hosts").read_text().splitlines(),
            [f"[ssh.github.com]:443 {key}" for key in GITHUB_META["ssh_keys"]],
        )

    def test_the_copy_on_the_new_mac_is_private(self) -> None:
        self.copy()
        self.assertEqual((self.new / "machine-backup").stat().st_mode & 0o777, 0o700)

    def test_the_old_mac_keeps_everything_and_gains_nothing(self) -> None:
        self.fill_the_old_home()
        before = {
            path: path.read_bytes() for path in self.old.rglob("*") if path.is_file()
        }
        self.copy()
        after = {
            path: path.read_bytes() for path in self.old.rglob("*") if path.is_file()
        }
        self.assertEqual(after, before)

    def test_a_second_run_finishes_an_interrupted_one(self) -> None:
        self.copy()
        (self.new / "machine-backup/Keys/AuthKey_TEST.p8").unlink()
        self.copy()
        self.assertTrue((self.new / "machine-backup/Keys/AuthKey_TEST.p8").exists())

    def use_rsync(self, body: str) -> None:
        self.fake("test-rsync", body)
        script = self.setup / "carry-keys-and-settings.sh"
        script.write_text(
            script.read_text().replace(
                "RSYNC=/opt/homebrew/bin/rsync", f"RSYNC={self.fakes}/test-rsync"
            )
        )

    def test_an_old_rsync_on_either_end_stops_before_copying(self) -> None:
        self.use_rsync(
            'if [[ $1 == --version && -e "$HOME/old-rsync" ]]; then echo "rsync  version 3.5.2  protocol version 33"; exit 0; fi\n'
            'exec /opt/homebrew/bin/rsync "$@"'
        )
        for home in (self.old, self.new):
            with self.subTest(home=home):
                marker = home / "old-rsync"
                marker.touch()
                result = self.run_script(
                    self.old, "carry-keys-and-settings.sh", "tyler@new", answers=""
                )
                marker.unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("3.5.3", result.stdout + result.stderr)
                self.assertFalse((self.new / "machine-backup").exists())
                self.assertFalse((self.old / "Desktop/machine-backup").exists())

    def copy_with_vanished_file(
        self, *, writable: bool
    ) -> subprocess.CompletedProcess[str]:
        destination = self.new / "probe"
        self.write(destination / "source/gone", "transient")
        self.write(destination / "source/kept", "important")
        blocked = self.old / "blocked"
        blocked.mkdir(mode=0o700 if writable else 0o500)
        self.use_rsync(
            f"""if [[ "$*" == */Keys/* ]]; then
  exec /opt/homebrew/bin/rsync -aX --no-D --mkpath -e ssh --rsync-path=/opt/homebrew/bin/rsync --temp-dir="$HOME/blocked" --delete-before --filter='P /source/kept' tyler@new:probe/source/ "{destination}/"
fi
exec /opt/homebrew/bin/rsync "$@" """
        )
        result = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers=""
        )
        self.assertIn("file has vanished", result.stderr)
        return result

    def test_a_vanished_file_cannot_hide_a_failed_write(self) -> None:
        result = self.copy_with_vanished_file(writable=False)
        self.assertIn("Permission denied", result.stderr)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertNotIn("~/Library/Fonts", result.stdout)

    def test_a_file_that_disappears_during_the_copy_does_not_stop_it(self) -> None:
        result = self.copy_with_vanished_file(writable=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("disappeared during the copy", result.stdout)
        self.assertEqual(
            (self.new / "machine-backup/Fonts/Font.ttf").read_text(), "font"
        )

    def test_a_file_another_user_owns_is_skipped(self) -> None:
        self.write(self.old / ".node_repl_history", "root's history")
        (self.old / ".node_repl_history").chmod(0)
        self.copy()
        self.assertFalse(
            (self.new / "machine-backup/histories/.node_repl_history").exists()
        )
        self.assertEqual(
            (self.new / "machine-backup/Fonts/Font.ttf").read_text(), "font"
        )

    def test_a_copy_that_fails_stops(self) -> None:
        self.use_rsync(
            'if [[ $1 == --version ]]; then exec /opt/homebrew/bin/rsync "$@"; fi\nexit 23'
        )
        result = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers="y"
        )
        self.assertEqual(result.returncode, 23)
        self.assertNotIn("~/Library/Fonts", result.stdout)

    def test_the_archive_folder_restores_too(self) -> None:
        self.copy()
        shutil.move(self.new / "machine-backup", self.root / "unpacked")
        result = self.run_script(
            self.new, "restore.sh", str(self.root / "unpacked"), answers=""
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (self.new / "Keys/AuthKey_TEST.p8").read_text(), "app store key"
        )

    def test_a_mac_that_cannot_be_reached_stops_before_copying(self) -> None:
        result = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@elsewhere", answers="y"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Remote Login", result.stdout)
        self.assertFalse((self.old / "Desktop/machine-backup").exists())

    def test_a_refused_keychain_dialog_stops_the_copy(self) -> None:
        self.write(self.old / "Library/Keychains/identity", "")
        self.write(self.old / "Library/Keychains/refuse", "")
        result = self.run_script(
            self.old, "carry-keys-and-settings.sh", "tyler@new", answers="y"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("were not exported", result.stdout)
        self.assertFalse((self.new / "machine-backup/Keys").exists())

    def test_restoring_nothing_explains_itself(self) -> None:
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage: restore.sh", result.stdout)

    def test_restoring_on_a_mac_with_no_role_stops_first(self) -> None:
        self.copy()
        (self.setup / "machines.conf").write_text("Other agent\n")
        result = self.run_script(self.new, "restore.sh", answers="")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.new / "Keys").exists())


if __name__ == "__main__":
    unittest.main()
