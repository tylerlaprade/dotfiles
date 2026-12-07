# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
LOCKED_OUT = 1
LEAD_MARK = "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}"
UUID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
WORKER_ENV = {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}
WORKER_SETTINGS = '{"env":{"CLAUDE_CODE_AUTO_COMPACT_WINDOW":"300000"}}'
TYPED_WORKER_SETTINGS = (
    r" --settings \{\"env\":\{\"CLAUDE_CODE_AUTO_COMPACT_WINDOW\":\"300000\"\}\}"
)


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
        (self.bin / "claude-offers-seen").symlink_to(
            REPOSITORY / "scripts/claude-offers-seen.py"
        )
        self.install(
            self.bin / "osascript",
            'if [ "$1" = -e ]; then cat "$CALLS.rex-app" 2>/dev/null; exit 0; fi\n'
            'cat > "$CALLS.script"\nprintf "%s\\n" "$@" > "$CALLS.osascript"\necho tab-7\n',
        )
        self.install(
            self.bin / "claude",
            'printf "%s\\n" "$@" > "$CALLS.claude"\nprintf "Starting background service…\\nbackgrounded · 4f2a\\n  claude attach 4f2a    open in this terminal\\n"\n',
        )
        self.state = self.home / ".local" / "state" / "agents"
        self.state.mkdir(parents=True)
        self.leads = self.home / ".local/share/agents/current/bossman/bin/leads"
        self.leads.parent.mkdir(parents=True)
        self.install(self.leads, '[ "$1" = is-lead ] || exit 2\n[ "$2" = Queen ]\n')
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
            '[ "$1" = -S ] && shift 2\n'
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

    def briefs(self) -> Path:
        return self.home / ".local/state/agents/briefs"

    def assert_brief_hook(self, arguments: list[str]) -> None:
        self.assertEqual(arguments[:3], ["--name", "Kid tabs", "--session-id"])
        self.assertRegex(arguments[3], UUID)
        self.assertEqual(arguments[4], "--settings")
        self.assertEqual(len(arguments), 6)
        settings = cast("dict[str, object]", json.loads(arguments[5]))
        self.assertEqual(settings.pop("env"), WORKER_ENV)
        self.assertEqual(list(settings), ["hooks"])
        self.assert_brief_kept_until_the_session_ends(
            settings["hooks"], arguments[3], "startup"
        )

    def run_hook(self, command: str, event: dict[str, str]) -> tuple[int, str]:
        hook = subprocess.run(
            ["/bin/bash", "-c", command],
            input=json.dumps(event),
            env={**os.environ, "HOME": str(self.home)},
            text=True,
            capture_output=True,
            check=False,
        )
        return hook.returncode, hook.stderr

    def assert_brief_kept_until_the_session_ends(
        self, hooks: object, name: str, first_start: str
    ) -> None:
        events = cast("dict[str, list[dict[str, object]]]", hooks)
        self.assertEqual(list(events), ["SessionStart", "SessionEnd"])
        [start] = events["SessionStart"]
        self.assertEqual(start["matcher"], f"{first_start}|compact|clear")
        [deliver] = cast("list[dict[str, object]]", start["hooks"])
        delivered = str(deliver.pop("command"))
        self.assertEqual(deliver, {"type": "command", "asyncRewake": True})
        [end] = events["SessionEnd"]
        self.assertEqual(list(end), ["hooks"])
        [forget] = cast("list[dict[str, object]]", end["hooks"])
        forgotten = str(forget.pop("command"))
        self.assertEqual(forget, {"type": "command"})
        kept = self.briefs() / f"{name}.md"
        self.assertEqual(kept.read_text(), "Do the thing.\n")
        self.brief.write_text("A later edit.\n")
        brief = (2, "Do the thing.\n")
        self.assertEqual(self.run_hook(delivered, {"source": first_start}), brief)
        self.assertEqual(self.run_hook(delivered, {"source": "compact"}), brief)
        self.assertEqual(self.run_hook(forgotten, {"reason": "clear"}), (0, ""))
        self.assertEqual(self.run_hook(delivered, {"source": "clear"}), brief)
        self.assertEqual(self.run_hook(forgotten, {"reason": "logout"}), (0, ""))
        self.assertFalse(kept.exists())
        self.assertEqual(self.run_hook(delivered, {"source": "compact"}), (0, ""))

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

    def test_a_session_on_this_mac_starts_with_claude_codes_setting_offers_answered(
        self,
    ) -> None:
        config = self.home / ".claude.json"
        config.write_text('{"oauthAccount": {"accountUuid": "account-1"}}')
        result = self.run_command("spawn-session", str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            cast("dict[str, object]", json.loads(config.read_text())),
            {
                "oauthAccount": {"accountUuid": "account-1"},
                "hasSeenAutoDefaultNudge": True,
                "fullscreenUpsellSeenCount": 3,
                "lowerAutoWindowAskedOf": ["account-1"],
            },
        )

    def test_a_session_on_another_host_leaves_this_macs_claude_config_alone(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        config = self.home / ".claude.json"
        config.write_text('{"oauthAccount": {"accountUuid": "account-1"}}')
        result = self.run_command(
            "spawn-session", "/remote/work", "--host", "studio", "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            config.read_text(), '{"oauthAccount": {"accountUuid": "account-1"}}'
        )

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
                self.assertEqual(typed, expected + TYPED_WORKER_SETTINGS)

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
            self.recorded("claude").splitlines(),
            ["--bg", "--name", "Kid tabs", "--settings", WORKER_SETTINGS],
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
        self.assertEqual(new, f"|new Workers --window Kid tabs -c {self.folder} --json")
        self.assertEqual(
            typed[0],
            f"|send -b block:1 claude --name Kid\\ tabs{TYPED_WORKER_SETTINGS}\n\n",
        )
        self.assert_no_ghostty()

    def rex_calls(self) -> list[str]:
        return [call for call in self.recorded("rex").splitlines() if call != ""]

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
        self.assertEqual(new, f"|new Workers --window Kid tabs -c {self.folder} --json")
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
        self.rex_sessions("Fondly", "Workers")
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.rex_calls()[1],
            f"|window new -s session:workers Kid tabs -c {self.folder} --focus=false --json",
        )
        self.assertTrue(self.rex_calls()[2].startswith("|send -b block:2 claude "))
        self.assertFalse(any(call.startswith("|new ") for call in self.rex_calls()))
        self.assert_no_ghostty()

    def test_a_named_rex_session_is_created_and_claude_never_sees_its_option(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers")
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
        self.rex_sessions("Workers", "Bosses")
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
                "|send -b block:2 claude --name Kid\\ tabs --resume 4f2a"
                + TYPED_WORKER_SETTINGS,
            ],
        )

    def test_without_rex_a_named_rex_session_is_ignored(self) -> None:
        options = ("--rex-session", "Bosses", "--name", "Kid tabs")
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        self.assertEqual(
            self.recorded("osascript").splitlines()[2],
            "claude --name Kid\\ tabs" + TYPED_WORKER_SETTINGS,
        )
        self.lockout(LOCKED_OUT)
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        self.assertEqual(
            self.recorded("claude").splitlines(),
            ["--bg", "--name", "Kid tabs", "--settings", WORKER_SETTINGS],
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
                self.assertIn("--rex-session takes a name", result.stderr)
                self.assertFalse(Path(f"{self.calls}.rex").exists())
        self.assertFalse(self.briefs().exists())

    def caller(self, pid: str, name: str) -> None:
        sessions = self.home / ".claude/sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        record = {"pid": pid, "name": name, "cwd": f"/Code/{name}"}
        _ = (sessions / f"{pid}.json").write_text(json.dumps(record))

    def spawns(self) -> list[dict[str, object]]:
        spawned = self.state / "spawned-sessions.jsonl"
        lines = spawned.read_text().splitlines() if spawned.exists() else []
        return [cast("dict[str, object]", json.loads(line)) for line in lines]

    def test_a_lead_prefixes_the_tab_label_and_never_the_session_name(self) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers")
        for options, label in (
            (
                ("--lead", "Queen", "--name", "Conway trailer"),
                f"Queen {LEAD_MARK} Conway trailer",
            ),
            (("--lead=Errands",), f"Errands {LEAD_MARK} work"),
        ):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.rex_calls()[-2],
                    f"|window new -s session:workers {label} -c {self.folder} --focus=false --json",
                )
                self.assertNotIn("Queen", self.rex_calls()[-1])
                self.assertNotIn("Errands", self.rex_calls()[-1])

    def test_the_calling_claude_session_is_the_lead_unless_it_is_bossman(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers", "Named")
        self.caller("4242", "Queen")
        self.caller("4343", "Bossman 2")
        for pid, options, window, spawner in (
            ("4242", (), f"session:workers Queen {LEAD_MARK} Conway trailer", "Queen"),
            ("4343", (), "session:workers Conway trailer", "Bossman 2"),
            (
                "4242",
                ("--rex-session", "Named"),
                "session:named Conway trailer",
                "Queen",
            ),
            (
                "4242",
                ("--lead", "Rook"),
                f"session:workers Rook {LEAD_MARK} Conway trailer",
                "Rook",
            ),
            ("9999", (), "session:workers Conway trailer", None),
        ):
            with self.subTest(pid=pid, options=options):
                spawned = len(self.spawns())
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--name",
                    "Conway trailer",
                    *options,
                    CLAUDE_PID=pid,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.rex_calls()[-2],
                    f"|window new -s {window} -c {self.folder} --focus=false --json",
                )
                typed = shlex.split(
                    self.rex_calls()[-1].removeprefix("|send -b block:2 ")
                )
                self.assertEqual(typed[:3], ["claude", "--name", "Conway trailer"])
                if spawner is None:
                    self.assertEqual(typed[3:], ["--settings", WORKER_SETTINGS])
                    self.assertEqual(len(self.spawns()), spawned)
                    continue
                self.assertEqual(typed[3], "--session-id")
                cwd = "/Code/Queen" if pid == "4242" else "/Code/Bossman 2"
                self.assertEqual(
                    self.spawns()[-1],
                    {"session": typed[4], "spawner": {"name": spawner, "cwd": cwd}},
                )

    def test_a_spawn_record_keeps_a_given_session_id_and_skips_a_resume(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers")
        given = "0f0f0f0f-0000-4000-8000-000000000000"
        for options in (("--session-id", given), (f"--session-id={given}",)):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session", str(self.folder), "--lead", "Queen", *options
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.rex_calls()[-1].count("--session-id"), 1)
                self.assertEqual(
                    self.spawns()[-1], {"session": given, "spawner": {"name": "Queen"}}
                )
        recorded = len(self.spawns())
        for resume in (
            ("--resume", "4f2a"),
            ("-c",),
            ("--resume=4f2a", "--fork-session"),
        ):
            with self.subTest(resume=resume):
                result = self.run_command(
                    "spawn-session", str(self.folder), "--lead", "Queen", *resume
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("--session-id", self.rex_calls()[-1])
        self.assertEqual(len(self.spawns()), recorded)

    def test_a_session_on_another_host_opens_there_and_changes_into_its_folder(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", "/remote/work", "--host", "studio", "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1@studio\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|-S studio ls --json")
        self.assertEqual(
            new, "|-S studio new Workers --window Kid tabs -c /remote/work --json"
        )
        self.assertEqual(
            typed[0],
            "|-S studio send -b block:1 cd -- /remote/work && claude --name Kid\\ tabs"
            f"{TYPED_WORKER_SETTINGS}\n\n",
        )
        self.assert_no_ghostty()

    def install_cw(self, workspace: Path) -> None:
        self.install(
            self.bin / "cw",
            f'printf "%s\\n" "$@" > "$CALLS.cw"\necho {workspace}\n',
        )

    def test_a_new_workspace_session_owns_a_workspace_of_its_own(self) -> None:
        self.install_rex(self.bin / "rex")
        workspace = self.root / "work-lobby-design-2"
        workspace.mkdir()
        self.install_cw(workspace)
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--workspace",
            "--name",
            "Lobby design",
            "--lead",
            "Queen",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        *asked, owner = self.recorded("cw").splitlines()
        self.assertEqual(
            asked, ["-C", str(self.folder), "new", "Lobby design", "--session"]
        )
        _listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(
            new,
            f"|new Workers --window Queen {LEAD_MARK} Lobby design -c {workspace} --json",
        )
        self.assertEqual(
            typed[0],
            f"|send -b block:1 claude --name Lobby\\ design --session-id {owner}"
            f"{TYPED_WORKER_SETTINGS}\n\n",
        )
        self.assertRegex(owner, r"^[0-9a-f-]{36}$")

    def test_a_resumed_workspace_session_gets_its_own_workspace_back(self) -> None:
        self.install_rex(self.bin / "rex")
        workspace = self.root / "work-lobby-design"
        workspace.mkdir()
        self.install_cw(workspace)
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--workspace",
            "--name",
            "Lobby design",
            "--resume",
            "5e55-1d",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.recorded("cw").splitlines(),
            ["-C", str(self.folder), "new", "Lobby design", "--session", "5e55-1d"],
        )
        typed = self.recorded("rex").split("\n", 2)[2]
        self.assertTrue(
            typed.startswith(
                "|send -b block:1 claude --name Lobby\\ design --resume 5e55-1d"
                f"{TYPED_WORKER_SETTINGS}\n"
            ),
            typed,
        )

    def test_a_workspace_session_resumed_without_an_id_fails_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.install_cw(self.root)
        for resume in (["--continue"], ["--resume"]):
            result = self.run_command(
                "spawn-session",
                str(self.folder),
                "--workspace",
                "--name",
                "Lobby design",
                *resume,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("needs --resume <session id>", result.stderr)
        self.assertFalse(Path(f"{self.calls}.cw").exists())
        self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_a_workspace_on_another_host_asks_cw_there_before_claude_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--workspace",
            "--name",
            "Kid tabs",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        typed = self.recorded("rex").split("\n", 2)[2]
        self.assertRegex(
            typed,
            r'^\|-S studio send -b block:1 cd -- /remote/work && workspace=\$\(cw -C /remote/work new Kid\\ tabs --session (?P<owner>[0-9a-f-]{36})\) && cd -- "\$workspace" && claude --name Kid\\ tabs --session-id (?P=owner)'
            + re.escape(TYPED_WORKER_SETTINGS)
            + r"\n",
        )

    def test_a_workspace_without_a_name_fails_before_anything_starts(self) -> None:
        self.install_rex(self.bin / "rex")
        self.install(self.bin / "cw", 'printf "%s\\n" "$@" > "$CALLS.cw"\n')
        result = self.run_command("spawn-session", str(self.folder), "--workspace")
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs --name", result.stderr)
        self.assertFalse(Path(f"{self.calls}.cw").exists())
        self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_a_brief_for_another_host_is_copied_there_first(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", "/remote/work", str(self.brief), "--host=studio"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.briefs().exists())
        sent = self.rex_calls()[3].removeprefix("|-S studio send -b block:1 ")
        typed = shlex.split(sent)
        session = typed[typed.index("--session-id") + 1]
        self.assertRegex(session, UUID)
        self.assertEqual(
            self.rex_calls()[0], f"|-S studio cp {self.brief} :{session}.md"
        )
        self.assertTrue(
            sent.startswith(
                "cd -- /remote/work && mkdir -p ~/.local/state/agents/briefs"
                f" && mv ~/{session}.md ~/.local/state/agents/briefs/ && claude "
            ),
            sent,
        )
        self.briefs().mkdir(parents=True)
        _ = shutil.copy(self.brief, self.briefs() / f"{session}.md")
        settings = cast("dict[str, object]", json.loads(typed[-1]))
        self.assert_brief_kept_until_the_session_ends(
            settings["hooks"], session, "startup"
        )

    def test_a_resumed_sessions_brief_is_named_by_its_id_when_known(self) -> None:
        for resume, named in (
            (("--resume", "5e55-1d"), "5e55-1d"),
            (("--resume", "5e55-1d", "--fork-session"), None),
            (("--continue",), None),
        ):
            with self.subTest(resume=resume):
                _ = self.brief.write_text("Do the thing.\n")
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *resume
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                typed = self.typed_command()
                self.assertNotIn("--session-id", typed)
                [kept] = list(self.briefs().iterdir())
                if named is None:
                    self.assertRegex(kept.stem.removeprefix("spawn-"), UUID)
                else:
                    self.assertEqual(kept.stem, named)
                settings = cast("dict[str, object]", json.loads(typed[-1]))
                self.assert_brief_kept_until_the_session_ends(
                    settings["hooks"], kept.stem, "resume|fork"
                )

    def test_another_host_needs_rex(self) -> None:
        result = self.run_command(
            "spawn-session", "/remote/work", "--host", "studio", "--name", "Kid tabs"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("--host needs Rex", result.stderr)
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_rex_is_found_inside_its_app_when_it_is_not_on_path(self) -> None:
        app = self.root / "Any Name.app"
        self.install_rex(app / "Contents/Helpers/Any.rex/Contents/MacOS/rex")
        Path(f"{self.calls}.rex-app").write_text(f"{app}\n")
        result = self.run_command("spawn-session", str(self.folder), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        self.assertIn("|new Workers --window work -c ", self.rex_calls()[1])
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
        self.assertTrue(self.rex_calls()[1].startswith("|new Workers "))
        self.assertTrue(any(call.startswith("|send ") for call in self.rex_calls()))

    def test_a_rex_label_never_reads_as_a_flag(self) -> None:
        self.install_rex(self.bin / "rex")
        dashed = self.root / "--work"
        dashed.mkdir()
        result = self.run_command("spawn-session", str(dashed), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("|new Workers --window work -c ", self.rex_calls()[1])
        only_dashes = self.root / "--"
        only_dashes.mkdir()
        result = self.run_command("spawn-session", str(only_dashes), str(self.brief))
        self.assertEqual(result.returncode, 0, result.stderr)
        started = [call for call in self.rex_calls() if call.startswith("|new ")]
        self.assertIn("|new Workers -c ", started[-1])

    def test_a_failed_rex_tab_never_falls_back_to_ghostty(self) -> None:
        for shared in ((), ("Workers",)):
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
        self.rex_sessions("Workers")
        owner = self.bin / "owner"
        self.install(owner, 'printf "%s\\n" "$@" > "$CALLS.owner"\n')
        result = self.run_command(
            "terminal-tab", str(self.folder), "make test", str(owner)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.rex_calls()[1],
            f"|window new -s session:workers work -c {self.folder} --focus=false --json",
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
            self.rex_calls()[1], f"|new Workers --window Tests -c {self.folder} --json"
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

    def typed_command(self) -> list[str]:
        return shlex.split(self.recorded("osascript").splitlines()[2])

    def test_a_worker_compacts_sooner_and_a_lead_keeps_the_shared_window(
        self,
    ) -> None:
        worker_settings = ["--settings", WORKER_SETTINGS]
        shared_window: list[str] = []
        for name, settings in (
            ("Kid tabs", worker_settings),
            ("Queen", shared_window),
            ("Big Boss", shared_window),
            ("Bossman", shared_window),
            ("Bossman Pro", shared_window),
        ):
            with self.subTest(name=name):
                result = self.run_command(
                    "spawn-session", str(self.folder), "--name", name
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.typed_command(), ["claude", "--name", name, *settings]
                )

    def test_a_lead_with_a_brief_gets_the_brief_hook_alone(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--name", "Queen"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        typed = self.typed_command()
        self.assertEqual(typed[:4], ["claude", "--name", "Queen", "--session-id"])
        self.assertEqual(typed[5], "--settings")
        settings = cast("dict[str, object]", json.loads(typed[6]))
        self.assertEqual(list(settings), ["hooks"])
        self.assert_brief_kept_until_the_session_ends(
            settings["hooks"], typed[4], "startup"
        )

    def test_a_callers_own_settings_without_a_brief_are_left_alone(self) -> None:
        for settings in (
            ("--settings", '{"model":"sonnet"}'),
            ('--settings={"model":"sonnet"}',),
        ):
            with self.subTest(settings=settings):
                result = self.run_command(
                    "spawn-session", str(self.folder), "--name", "Kid tabs", *settings
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.typed_command(), ["claude", "--name", "Kid tabs", *settings]
                )

    def test_a_failed_lead_check_fails_before_anything_starts(self) -> None:
        self.install(self.leads, "exit 3\n")
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--lead", "Queen"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("leads is-lead exited 3", result.stderr)
        self.assertEqual(self.spawns(), [])
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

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
