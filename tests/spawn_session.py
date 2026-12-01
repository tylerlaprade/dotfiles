# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
LOCKED_OUT = 1


@final
class SpawnSessionTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.home = self.root / "home"
        (self.home / ".cargo/bin").mkdir(parents=True)
        self.calls = self.root / "calls"
        self.folder = self.root / "work"
        self.folder.mkdir()
        self.brief = self.root / "my brief.md"
        self.brief.write_text("Do the thing.\n")
        for name in (
            "ghostty-tab",
            "rex-path",
            "rex-tab",
            "spawn-session",
            "terminal-tab",
        ):
            (self.bin / name).symlink_to(REPOSITORY / f"scripts/bin/{name}.sh")
        self.install(
            self.bin / "osascript",
            'if [ "$1" = -e ]; then cat "$CALLS.rex-app" 2>/dev/null; exit 0; fi\n'
            'cat > "$CALLS.script"\nprintf "%s\\n" "$@" > "$CALLS.osascript"\necho tab-7\n',
        )
        self.install(
            self.bin / "claude",
            'printf "%s\\n" "$@" > "$CALLS.claude"\nprintf "Starting background service…\\nbackgrounded · 4f2a\\n  claude attach 4f2a    open in this terminal\\n"\n',
        )
        self.lockout(0)

    def install(self, path: Path, body: str) -> None:
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def lockout(self, status: int) -> None:
        self.install(
            self.home / ".cargo/bin/session-guard",
            f'printf "%s\\n" "$*" >> "$CALLS.guard"\n[ "$1 ${{2:-}}" = "lockout " ] && exit {status}\nexit 0\n',
        )

    def install_rex(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.install(
            path,
            'printf "%s%s|%s\\n" "${REX_SESSION:-}" "${REX_BLOCK:-}" "$*" >> "$CALLS.rex"\n'
            'case "$1" in\n'
            '  ls) cat "$CALLS.rex-sessions" ;;\n'
            '  new) cat "$CALLS.rex-reply"; exit "$(cat "$CALLS.rex-status")" ;;\n'
            '  window) cat "$CALLS.rex-window"; exit "$(cat "$CALLS.rex-status")" ;;\n'
            "esac\n",
        )
        self.rex_sessions()
        Path(f"{self.calls}.rex-reply").write_text(
            '{"session_id":"session:1","initial_windows":[{"block_ids":["block:1"]}]}\n'
        )
        Path(f"{self.calls}.rex-window").write_text(
            '{"window_id":"window:2","block_ids":["block:2"]}\n'
        )
        Path(f"{self.calls}.rex-status").write_text("0\n")

    def rex_sessions(self, *labels: str) -> None:
        sessions = ",".join(
            f'{{"session_id":"session:{label.lower()}","label":"{label}"}}'
            for label in labels
        )
        Path(f"{self.calls}.rex-sessions").write_text(f'{{"sessions":[{sessions}]}}\n')

    def run_command(
        self, *arguments: str, **extra_environment: str
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS": str(self.calls),
            "TMPDIR": str(self.root),
            **extra_environment,
        }
        return subprocess.run(
            arguments,
            env=environment,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )

    def recorded(self, kind: str) -> str:
        return Path(f"{self.calls}.{kind}").read_text()

    def assert_brief_hook(self, arguments: list[str]) -> None:
        self.assertEqual(arguments[:3], ["--name", "Kid tabs", "--settings"])
        self.assertEqual(len(arguments), 4)
        settings = cast(
            "dict[str, dict[str, list[dict[str, list[dict[str, object]]]]]]",
            json.loads(arguments[3]),
        )
        [hook] = settings["hooks"]["SessionStart"][0]["hooks"]
        command = str(hook.pop("command"))
        self.assertEqual(hook, {"type": "command", "asyncRewake": True})
        self.brief.write_text("A later edit.\n")
        runs = [
            subprocess.run(
                ["/bin/bash", "-c", command],
                text=True,
                capture_output=True,
                check=False,
            )
            for _ in range(2)
        ]
        self.assertEqual(
            [(run.returncode, run.stderr) for run in runs],
            [(2, "Do the thing.\n"), (0, "")],
        )

    def test_tab_types_the_command_and_keeps_the_previous_tab_selected(self) -> None:
        result = self.run_command("ghostty-tab", str(self.folder), "make test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        arguments = self.recorded("osascript").splitlines()
        self.assertEqual(arguments[1:3], [str(self.folder), "make test"])
        script = self.recorded("script")
        self.assertIn(
            'if frontAppId is not "" then tell application id frontAppId to activate',
            script,
        )
        self.assertIn(
            "activate window (first window whose id is previousWindowId)", script
        )
        self.assertIn("set previousId to id of selected tab of mainWindow", script)
        self.assertIn(
            "if selected of t then select tab (first tab of mainWindow whose id is previousId)",
            script,
        )
        self.assertIn("lockout --wait", self.recorded("guard"))

    def test_session_is_typed_into_a_tab_with_its_options_and_brief(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        command, *arguments = shlex.split(self.recorded("osascript").splitlines()[2])
        self.assertEqual(command, "claude")
        self.assert_brief_hook(arguments)
        self.assertFalse(Path(f"{self.calls}.claude").exists())

    def test_session_starts_in_the_background_during_a_lockout(self) -> None:
        self.lockout(LOCKED_OUT)
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        background, *arguments = self.recorded("claude").splitlines()
        self.assertEqual(background, "--bg")
        self.assert_brief_hook(arguments)
        self.assertIn("attach-after-lockout 4f2a", self.recorded("guard"))
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_without_a_brief_the_session_starts_idle_in_a_tab(self) -> None:
        for arguments in ((), ("--name", "Kid tabs")):
            with self.subTest(arguments=arguments):
                result = self.run_command("spawn-session", str(self.folder), *arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                typed = self.recorded("osascript").splitlines()[2]
                expected = (
                    "claude --name Kid\\ tabs" if len(arguments) > 0 else "claude"
                )
                self.assertEqual(typed, expected)

    def test_without_a_brief_a_lockout_starts_an_idle_background_session(
        self,
    ) -> None:
        self.lockout(LOCKED_OUT)
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        self.assertEqual(
            self.recorded("claude").splitlines(), ["--bg", "--name", "Kid tabs"]
        )
        self.assertIn("attach-after-lockout 4f2a", self.recorded("guard"))

    def test_without_a_brief_rex_types_only_the_command(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(new, f"|new Claude --window Kid tabs -c {self.folder} --json")
        self.assertEqual(typed[0], "|send -b block:1 claude --name Kid\\ tabs\n\n")
        self.assert_no_ghostty()

    def rex_calls(self) -> list[str]:
        return self.recorded("rex").splitlines()

    def assert_no_ghostty(self) -> None:
        self.assertFalse(Path(f"{self.calls}.osascript").exists())
        self.assertFalse(Path(f"{self.calls}.guard").exists())

    def test_session_starts_in_a_rex_terminal_with_rex_on_path(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(new, f"|new Claude --window Kid tabs -c {self.folder} --json")
        sent = typed[0].removeprefix("|send -b block:1 ")
        self.assertTrue(sent.endswith("\n\n"))
        command, *arguments = shlex.split(sent)
        self.assertEqual(command, "claude")
        self.assert_brief_hook(arguments)
        self.assert_no_ghostty()

    def test_later_sessions_open_as_background_tabs_in_the_shared_session(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Fondly", "Claude")
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.rex_calls()[1],
            f"|window new -s session:claude Kid tabs -c {self.folder} --focus=false --json",
        )
        self.assertTrue(self.rex_calls()[2].startswith("|send -b block:2 claude "))
        self.assertFalse(any(call.startswith("|new ") for call in self.rex_calls()))
        self.assert_no_ghostty()

    def test_a_named_rex_session_is_created_and_claude_never_sees_its_option(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Claude")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--rex-session",
            "Bosses",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(new, f"|new Bosses --window Kid tabs -c {self.folder} --json")
        command, *arguments = shlex.split(typed[0].removeprefix("|send -b block:1 "))
        self.assertEqual(command, "claude")
        self.assert_brief_hook(arguments)
        self.assert_no_ghostty()

    def test_later_sessions_open_as_background_tabs_in_a_named_rex_session(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Claude", "Bosses")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--rex-session=Bosses",
            "--name",
            "Kid tabs",
            "--resume",
            "4f2a",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.rex_calls()[1:3],
            [
                f"|window new -s session:bosses Kid tabs -c {self.folder} --focus=false --json",
                "|send -b block:2 claude --name Kid\\ tabs --resume 4f2a",
            ],
        )

    def test_without_rex_a_named_rex_session_is_ignored(self) -> None:
        options = ("--rex-session", "Bosses", "--name", "Kid tabs")
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        self.assertEqual(
            self.recorded("osascript").splitlines()[2], "claude --name Kid\\ tabs"
        )
        self.lockout(LOCKED_OUT)
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        self.assertEqual(
            self.recorded("claude").splitlines(), ["--bg", "--name", "Kid tabs"]
        )

    def test_a_rex_session_option_without_a_label_fails_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        for options in (
            ("--rex-session",),
            ("--rex-session=",),
            ("--rex-session", "--name", "Kid tabs"),
        ):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *options
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("takes the label of a Rex session", result.stderr)
                self.assertFalse(Path(f"{self.calls}.rex").exists())
        self.assertEqual(list(self.root.glob("spawn-brief.*")), [])

    def test_rex_is_found_inside_its_app_when_it_is_not_on_path(self) -> None:
        app = self.root / "Any Name.app"
        self.install_rex(app / "Contents/Helpers/Any.rex/Contents/MacOS/rex")
        Path(f"{self.calls}.rex-app").write_text(f"{app}\n")
        result = self.run_command("spawn-session", str(self.folder), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        self.assertIn("|new Claude --window work -c ", self.rex_calls()[1])
        self.assert_no_ghostty()

    def test_a_rex_terminal_can_start_a_session_outside_its_own_session(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            REX_SESSION="session:mine",
            REX_BLOCK="block:mine",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.rex_calls()[1].startswith("|new Claude "))
        self.assertTrue(any(call.startswith("|send ") for call in self.rex_calls()))

    def test_a_rex_label_never_reads_as_a_flag(self) -> None:
        self.install_rex(self.bin / "rex")
        dashed = self.root / "--work"
        dashed.mkdir()
        result = self.run_command("spawn-session", str(dashed), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("|new Claude --window work -c ", self.rex_calls()[1])
        only_dashes = self.root / "--"
        only_dashes.mkdir()
        result = self.run_command("spawn-session", str(only_dashes), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        started = [call for call in self.rex_calls() if call.startswith("|new ")]
        self.assertIn("|new Claude -c ", started[-1])

    def test_a_failed_rex_tab_never_falls_back_to_ghostty(self) -> None:
        for shared in ((), ("Claude",)):
            with self.subTest(shared=shared):
                self.install_rex(self.bin / "rex")
                self.rex_sessions(*shared)
                Path(f"{self.calls}.rex-status").write_text("3\n")
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief)
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assert_no_ghostty()

    def test_terminal_tab_types_into_a_rex_tab_named_for_its_folder(self) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Claude")
        owner = self.bin / "owner"
        self.install(owner, 'printf "%s\\n" "$@" > "$CALLS.owner"\n')
        result = self.run_command(
            "terminal-tab", str(self.folder), "make test", str(owner)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.rex_calls()[1],
            f"|window new -s session:claude work -c {self.folder} --focus=false --json",
        )
        self.assertTrue(self.recorded("rex").endswith("|send -b block:2 make test\n\n"))
        self.assertFalse(Path(f"{self.calls}.owner").exists())
        self.assert_no_ghostty()

    def test_terminal_tab_without_rex_opens_a_ghostty_tab(self) -> None:
        result = self.run_command("terminal-tab", str(self.folder), "make test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        self.assertEqual(
            self.recorded("osascript").splitlines()[1:3],
            [str(self.folder), "make test"],
        )
        self.assertIn("lockout --wait", self.recorded("guard"))

    def test_rex_tab_takes_its_label_and_fails_without_rex(self) -> None:
        result = self.run_command("rex-tab", str(self.folder), "make test")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Rex is not installed", result.stderr)
        self.install_rex(self.bin / "rex")
        result = self.run_command("rex-tab", str(self.folder), "make test", "Tests")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.rex_calls()[1], f"|new Claude --window Tests -c {self.folder} --json"
        )
        result = self.run_command(
            "rex-tab", str(self.folder), "make test", "", "Bosses"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        started = [call for call in self.rex_calls() if call.startswith("|new ")]
        self.assertEqual(
            started[-1], f"|new Bosses --window work -c {self.folder} --json"
        )

    def test_missing_folder_fails_before_anything_starts(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", str(self.root / "missing"), str(self.brief)
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("no folder", result.stderr)
        self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_a_brief_with_its_own_settings_fails_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        for settings in (("--settings", "{}"), ("--settings={}",)):
            with self.subTest(settings=settings):
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *settings
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("Claude honors only one", result.stderr)
                self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_unreadable_brief_fails_before_anything_starts(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.root / "missing.md")
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read", result.stderr)
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_background_owner_checks_permission_before_opening_a_tab(self) -> None:
        owner = self.bin / "owner"
        self.install(owner, 'printf "%s\\n" "$@" > "$CALLS.owner"\nexit 1\n')
        result = self.run_command(
            "ghostty-tab", str(self.folder), "make test", str(owner)
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.recorded("owner"), "check\n")
        self.assertIn("lockout --wait", self.recorded("guard"))
        self.assertFalse(Path(f"{self.calls}.osascript").exists())


if __name__ == "__main__":
    unittest.main()
