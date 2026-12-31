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
HELPERS = REPOSITORY / "scripts/bin"
LOCKED_OUT = 1
FULL = (
    'Error: stream response "control-4" failed: limit reached: the session already has its '
    "maximum of 64 windows; close one before opening another (status=409 code=conflict)"
)
LEAD_MARK = "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}"
OFF_THE_PHONE = ["--settings", '{"remoteControlAtStartup":false}']
UUID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
BRIEF_HOOK = REPOSITORY / ".claude/hooks/brief.sh"
CLAUDE_PID = "4242"
HOST_CONFIG_COPY = "|-S studio cp :.claude.json "
HOST_REPOSITORY_LOOKUP = re.compile(r"^\|-S studio cp :/(?:.*/)?\.git ")
WORKER: dict[str, object] = {
    "actorKind": "agent",
    "sessionId": "worker-session",
    "harness": "claude",
    "name": "Kid tabs",
    "registeredLead": None,
    "worker": True,
}
LEAD = WORKER | {"name": "Queen", "registeredLead": "Queen", "worker": None}
BIG_BOSS = WORKER | {"name": "Big Boss", "worker": None}
HUMAN: dict[str, object] = {"actorKind": "human", "registeredLead": None}
UNKNOWN: dict[str, object] = {"actorKind": "unknown", "registeredLead": None}
type GuardCase = tuple[str, dict[str, object], tuple[str, ...], str | None]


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
        for helper in sorted(HELPERS.iterdir()):
            (self.bin / helper.name.removesuffix(".sh")).symlink_to(helper)
        self.install(
            self.bin / "osascript",
            'if [ "$1" = -e ]; then cat "$CALLS.rex-app" 2>/dev/null; exit 0; fi\n'
            'cat > "$CALLS.script"\nprintf "%s\\n" "$@" > "$CALLS.osascript"\necho tab-7\n',
        )
        self.install(
            self.bin / "claude",
            'printf "%s\\n" "$@" > "$CALLS.claude"\nprintf "Starting background service…\\nbackgrounded · 4f2a\\n  claude attach 4f2a    open in this terminal\\n"\n',
        )
        self.install(self.bin / "claude-offers-seen", "exit 0\n")
        self.state = self.home / ".local" / "state" / "agents"
        self.state.mkdir(parents=True)
        self.leads = self.home / ".local/share/agents/current/bossman/bin/leads"
        self.leads.parent.mkdir(parents=True)
        self.install(
            self.leads,
            'printf "%s\\n" "$*" >> "$CALLS.leads"\n'
            'case "$1" in\n'
            '  is-lead) [ "$2" = Queen ] ;;\n'
            '  on-phone) [ "$2" = Rook ] ;;\n'
            '  actor) cat "$CALLS.actor" ;;\n'
            '  identity) case "$2" in\n'
            '    lead-session) echo \'{"name":"Queen","registeredLead":"Queen"}\' ;;\n'
            '    big-boss-session) echo \'{"name":"Big Boss","registeredLead":null}\' ;;\n'
            '    bound-session) echo \'{"name":"Read the brief","registeredLead":"Queen"}\' ;;\n'
            '    running-session) echo \'{"name":"Kid tabs","registeredLead":null,"running":true}\' ;;\n'
            '    running-lead) echo \'{"name":"Queen","registeredLead":"Queen","running":true}\' ;;\n'
            "    missing-session) echo 'leads: No session missing-session is recorded here' >&2; exit 75 ;;\n"
            '    *) echo \'{"name":"Kid tabs","registeredLead":null}\' ;;\n'
            "  esac ;;\n"
            "  *) exit 2 ;;\n"
            "esac\n",
        )
        self.install(
            self.leads.with_name("on-host"),
            'printf "%s\\n" "$*" >> "$CALLS.on-host"\n'
            'tool=$2\nshift 2\nexec "${0%/*}/$tool" "$@"\n',
        )
        self.actor({"actorKind": "human", "registeredLead": None})
        self.lockout(0)
        self.claude_trusts(
            self.home / ".claude.json",
            {self.root.resolve(): True, self.folder.resolve(): True},
        )

    def claude_trusts(self, config: Path, folders: dict[Path, bool]) -> None:
        projects = {
            str(folder): {"hasTrustDialogAccepted": trusted}
            for folder, trusted in folders.items()
        }
        config.write_text(json.dumps({"projects": projects}))

    def host_config(self) -> Path:
        return Path(f"{self.calls}.host-claude-json")

    def assert_copies_removed(self, rex_calls: list[str]) -> None:
        copies = [
            Path(call.removeprefix(HOST_CONFIG_COPY))
            for call in rex_calls
            if call.startswith(HOST_CONFIG_COPY)
        ]
        self.assertEqual([copy for copy in copies if copy.exists()], [])

    def install(self, path: Path, body: str) -> None:
        path.unlink(missing_ok=True)
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def use_the_real_claude_offers_seen(self) -> None:
        stand_in = self.bin / "claude-offers-seen"
        stand_in.unlink()
        stand_in.symlink_to(HELPERS / "claude-offers-seen")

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
            '  window) if [ -f "$CALLS.rex-error" ]; then cat "$CALLS.rex-error" >&2; fi; cat "$CALLS.rex-window"; exit "$(cat "$CALLS.rex-status")" ;;\n'
            '  whoami) echo \'{"principal":{"kind":"tailscale"},"account":"tyler"}\' ;;\n'
            '  cp) case "$2" in\n'
            '    :.claude.json) cp "$CALLS.host-claude-json" "$3" ;;\n'
            "    :*/.git) at=$CALLS.host-files${2#:}\n"
            '      if [ -d "$at" ]; then echo "Error: ${2#:}: is a directory; copying one needs recursion" >&2; exit 1\n'
            '      elif [ -f "$at" ]; then cp "$at" "$3"\n'
            '      else echo "Error: not found: stat ${2#:}: no such file or directory" >&2; exit 1; fi ;;\n'
            "  esac ;;\n"
            "esac\n",
        )
        self.claude_trusts(
            self.host_config(), {Path("/remote"): True, Path("/remote/work"): True}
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
            timeout=60,
            check=False,
        )

    def recorded(self, kind: str) -> str:
        return Path(f"{self.calls}.{kind}").read_text()

    def briefs(self) -> Path:
        return self.home / ".local/state/agents/briefs"

    def assert_brief_hook(self, arguments: list[str]) -> None:
        self.assertEqual(
            arguments[:5], ["--name", "Kid tabs", "--model", "opus", "--session-id"]
        )
        self.assertRegex(arguments[5], UUID)
        self.assertEqual(len(arguments), 6)
        self.assert_brief_kept_until_the_session_ends(arguments[5], "startup")

    def run_hook(
        self, event: str, fields: dict[str, str], *, cwd: Path | None = None
    ) -> tuple[int, str]:
        hook = subprocess.run(
            [str(BRIEF_HOOK), event],
            input=json.dumps({"hook_event_name": event, **fields}),
            env={**os.environ, "HOME": str(self.home), "CLAUDE_PID": CLAUDE_PID},
            text=True,
            capture_output=True,
            check=False,
            cwd=cwd,
        )
        return hook.returncode, hook.stdout if event == "context" else hook.stderr

    def assert_brief_kept_until_the_session_ends(
        self, session: str, first_start: str
    ) -> None:
        kept = self.briefs() / f"{session}.md"
        self.assertEqual(kept.read_text(), "Do the thing.\n")
        self.brief.write_text("A later edit.\n")
        brief = (2, "Do the thing.\n")
        cleared = "0c1ea5ed-0000-4000-8000-000000000000"
        for event, fields, outcome in (
            ("start", {"session_id": session, "source": first_start}, brief),
            ("start", {"session_id": session, "source": "compact"}, brief),
            (
                "start",
                {"session_id": session, "source": "compact", "agent_id": "a1b2"},
                (0, ""),
            ),
            ("end", {"session_id": session, "reason": "clear"}, (0, "")),
            ("start", {"session_id": cleared, "source": "clear"}, brief),
            ("start", {"session_id": cleared, "source": "compact"}, brief),
            ("end", {"session_id": cleared, "reason": "prompt_input_exit"}, (0, "")),
            ("start", {"session_id": cleared, "source": "resume"}, (0, "")),
        ):
            with self.subTest(event=event, **fields):
                self.assertEqual(self.run_hook(event, fields), outcome)
        self.assertEqual(list(self.briefs().iterdir()), [])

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
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        command, *arguments = shlex.split(self.recorded("osascript").splitlines()[2])
        self.assertEqual(command, "claude")
        self.assert_brief_hook(arguments)
        self.assertFalse(Path(f"{self.calls}.claude").exists())

    def test_a_session_on_this_mac_runs_claude_offers_seen(self) -> None:
        self.use_the_real_claude_offers_seen()
        config = self.home / ".claude.json"
        unanswered = json.dumps(
            {
                "oauthAccount": {"accountUuid": "account-1"},
                "projects": {
                    str(self.root.resolve()): {"hasTrustDialogAccepted": True}
                },
            }
        )
        config.write_text(unanswered)
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--model", "opus"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(config.read_text(), unanswered)

    def test_a_session_on_another_host_leaves_this_macs_claude_config_alone(
        self,
    ) -> None:
        self.use_the_real_claude_offers_seen()
        self.install_rex(self.bin / "rex")
        config = self.home / ".claude.json"
        config.write_text('{"oauthAccount": {"accountUuid": "account-1"}}')
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            config.read_text(), '{"oauthAccount": {"accountUuid": "account-1"}}'
        )

    def test_session_starts_in_the_background_during_a_lockout(self) -> None:
        self.lockout(LOCKED_OUT)
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        background, *arguments = self.recorded("claude").splitlines()
        self.assertEqual(background, "--bg")
        self.assert_brief_hook(arguments)
        self.assertIn("attach-after-lockout 4f2a", self.recorded("guard"))
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_a_new_session_without_a_name_is_refused_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        for options in (
            ("--model", "opus"),
            ("--name", "--model", "opus"),
            ("--name=", "--model", "opus"),
            ("--session-id", "0f0f0f0f-0000-4000-8000-000000000000", "--model", "opus"),
            ("--lead", "Queen", "--model", "opus"),
            ("--harness", "codex"),
            ("--harness", "codex", "--model", "gpt-5"),
        ):
            for brief in ((), (str(self.brief),)):
                with self.subTest(options=options, brief=brief):
                    result = self.run_command(
                        "spawn-session", str(self.folder), *brief, *options
                    )
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("--name", result.stderr)
                    self.assertIn("role or task", result.stderr)
                    self.assertFalse(Path(f"{self.calls}.rex").exists())
        self.assertFalse(self.briefs().exists())
        self.assertEqual(self.spawns(), [])

    def test_a_resumed_session_needs_no_name(self) -> None:
        for options in (("--resume", "4f2a"), ("--resume=4f2a",), ("--continue",)):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_without_a_brief_the_session_starts_idle_in_a_tab(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--model", "opus"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.recorded("osascript").splitlines()[2],
            "claude --name Kid\\ tabs --model opus",
        )

    def test_without_a_brief_a_lockout_starts_an_idle_background_session(
        self,
    ) -> None:
        self.lockout(LOCKED_OUT)
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--model", "opus"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        self.assertEqual(
            self.recorded("claude").splitlines(),
            ["--bg", "--name", "Kid tabs", "--model", "opus"],
        )
        self.assertIn("attach-after-lockout 4f2a", self.recorded("guard"))

    def test_without_a_brief_rex_types_only_the_command(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--model", "opus"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(new, f"|new Workers --window Kid tabs -c {self.folder} --json")
        self.assertEqual(
            typed[0], "|send -b block:1 claude --name Kid\\ tabs --model opus\n\n"
        )
        self.assert_no_ghostty()

    def rex_calls(self) -> list[str]:
        return [
            call
            for call in self.recorded("rex").splitlines()
            if call != "" and HOST_REPOSITORY_LOOKUP.match(call) is None
        ]

    def untagged(self, call: str) -> str:
        return re.sub(r" --env SPAWNED_SESSION=.*", "", call)

    def assert_tagged(self, session: str) -> None:
        opened, sent = self.rex_calls()[-2:]
        line = re.sub(r"^.*?send -b \S+ ", "", sent)
        self.assertTrue(
            opened.endswith(
                f" --json --env SPAWNED_SESSION={session} --env SPAWNED_LINE={line}"
            ),
            f"{opened}\n{sent}",
        )

    def test_a_tab_carries_the_session_it_was_opened_for(self) -> None:
        self.install_rex(self.bin / "rex")
        session = "00000000-0000-0000-0000-000000000003"
        for sessions in ((), ("Workers",)):
            self.rex_sessions(*sessions)
            for options in (
                ("--session-id", session, "--name", "Kid tabs", "--model", "opus"),
                (f"--session-id={session}", "--name", "Kid tabs", "--model", "opus"),
                ("--resume", session),
                (f"--resume={session}",),
            ):
                with self.subTest(sessions=sessions, options=options):
                    result = self.run_command(
                        "spawn-session", str(self.folder), *options
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assert_tagged(session)
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--lead",
            "Queen",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_tagged(str(self.spawns()[-1]["session"]))

    def test_a_tab_on_another_host_carries_the_line_typed_there(self) -> None:
        self.install_rex(self.bin / "rex")
        Path(f"{self.calls}.host-files/remote/work/.git").mkdir(parents=True)
        session = "00000000-0000-0000-0000-000000000003"
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            str(self.brief),
            "--host",
            "studio",
            "--session-id",
            session,
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(" cd -- /remote/work && mkdir -p ", self.rex_calls()[-1])
        self.assert_tagged(session)

    def test_a_tab_whose_session_is_not_certain_carries_none(self) -> None:
        self.install_rex(self.bin / "rex")
        for command, *options in (
            ("spawn-session", "--name", "Kid tabs", "--model", "opus"),
            ("spawn-session", "--continue"),
            ("spawn-session", "--resume", "4f2a", "--fork-session"),
            ("terminal-tab", "make test"),
        ):
            with self.subTest(command=command, options=options):
                result = self.run_command(command, str(self.folder), *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.rex_calls()[-2].endswith(" --json"))

    def assert_no_ghostty(self) -> None:
        self.assertFalse(Path(f"{self.calls}.osascript").exists())
        self.assertFalse(Path(f"{self.calls}.guard").exists())

    def test_session_starts_in_a_rex_terminal_with_rex_on_path(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(
            self.untagged(new),
            f"|new Workers --window Kid tabs -c {self.folder} --json",
        )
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
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            self.untagged(self.rex_calls()[1]),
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
            "--model",
            "opus",
            "--rex-session",
            "Bosses",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(listed, "|ls --json")
        self.assertEqual(
            self.untagged(new), f"|new Bosses --window Kid tabs -c {self.folder} --json"
        )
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
            "--model",
            "opus",
            "--resume",
            "4f2a",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:2\n")
        self.assertEqual(
            [self.untagged(call) for call in self.rex_calls()[1:3]],
            [
                f"|window new -s session:bosses Kid tabs -c {self.folder} --focus=false --json",
                "|send -b block:2 claude --name Kid\\ tabs --model opus --resume 4f2a",
            ],
        )

    def test_without_rex_a_named_rex_session_is_ignored(self) -> None:
        options = ("--rex-session", "Bosses", "--name", "Kid tabs", "--model", "opus")
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tab-7\n")
        self.assertEqual(
            self.recorded("osascript").splitlines()[2],
            "claude --name Kid\\ tabs --model opus",
        )
        self.lockout(LOCKED_OUT)
        result = self.run_command("spawn-session", str(self.folder), *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "background 4f2a\n")
        self.assertEqual(
            self.recorded("claude").splitlines(),
            ["--bg", "--name", "Kid tabs", "--model", "opus"],
        )

    def test_a_rex_session_option_without_a_label_fails_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        for options in (
            ("--rex-session",),
            ("--rex-session=",),
            ("--rex-session", "--name", "Kid tabs", "--model", "opus"),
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
        record = {
            "pid": pid,
            "sessionId": f"session-of-{pid}",
            "name": name,
            "cwd": f"/Code/{name}",
        }
        _ = (sessions / f"{pid}.json").write_text(json.dumps(record))

    def actor(self, record: dict[str, object]) -> None:
        _ = Path(f"{self.calls}.actor").write_text(json.dumps(record) + "\n")

    def spawns(self) -> list[dict[str, object]]:
        spawned = self.state / "spawned-sessions.jsonl"
        lines = spawned.read_text().splitlines() if spawned.exists() else []
        return [cast("dict[str, object]", json.loads(line)) for line in lines]

    def test_a_lead_prefixes_the_tab_label_and_never_the_session_name(self) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers")
        for options, label in (
            (
                ("--lead", "Queen", "--name", "Conway trailer", "--model", "opus"),
                f"Queen {LEAD_MARK} Conway trailer",
            ),
            (("--lead=Errands", "--resume", "4f2a"), f"Errands {LEAD_MARK} work"),
        ):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.untagged(self.rex_calls()[-2]),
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
                    "--model",
                    "opus",
                    *options,
                    CLAUDE_PID=pid,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.untagged(self.rex_calls()[-2]),
                    f"|window new -s {window} -c {self.folder} --focus=false --json",
                )
                typed = shlex.split(
                    self.rex_calls()[-1].removeprefix("|send -b block:2 ")
                )
                self.assertEqual(
                    typed[:5], ["claude", "--name", "Conway trailer", "--model", "opus"]
                )
                if spawner is None:
                    self.assertEqual(len(typed), 5)
                    self.assertEqual(len(self.spawns()), spawned)
                    continue
                self.assertEqual(typed[5], "--session-id")
                cwd = "/Code/Queen" if pid == "4242" else "/Code/Bossman 2"
                caller = (
                    {}
                    if spawner == "Rook"
                    else {"sessionId": f"session-of-{pid}", "harness": "claude"}
                )
                self.assertEqual(
                    self.spawns()[-1],
                    {
                        "session": typed[6],
                        "worker": True,
                        "spawner": caller | {"name": spawner, "cwd": cwd},
                    },
                )

    def test_a_spawn_record_keeps_a_given_session_id_and_skips_a_resume(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers")
        given = "0f0f0f0f-0000-4000-8000-000000000000"
        for options in (
            ("--session-id", given, "--name", "Kid tabs", "--model", "opus"),
            (f"--session-id={given}", "--name", "Kid tabs", "--model", "opus"),
        ):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session", str(self.folder), "--lead", "Queen", *options
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.rex_calls()[-1].count("--session-id"), 1)
                self.assertEqual(
                    self.spawns()[-1],
                    {"session": given, "worker": True, "spawner": {"name": "Queen"}},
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
        Path(f"{self.calls}.host-files/remote/work/.git").mkdir(parents=True)
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1@studio\n")
        whoami, looked_up, copied, listed, new, *typed = self.recorded("rex").split(
            "\n", 5
        )
        self.assertEqual(whoami, "|-S studio whoami --json")
        self.assertRegex(looked_up, HOST_REPOSITORY_LOOKUP)
        self.assertTrue(copied.startswith(HOST_CONFIG_COPY), copied)
        self.assert_copies_removed([copied])
        self.assertEqual(listed, "|-S studio ls --json")
        self.assertEqual(
            new, "|-S studio new Workers --window Kid tabs -c /remote/work --json"
        )
        self.assertEqual(
            typed[0],
            "|-S studio send -b block:1 cd -- /remote/work && claude --name Kid\\ tabs --model opus\n\n",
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
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        *asked, owner = self.recorded("cw").splitlines()
        self.assertEqual(
            asked, ["-C", str(self.folder), "new", "Lobby design", "--session"]
        )
        _listed, new, *typed = self.recorded("rex").split("\n", 2)
        self.assertEqual(
            self.untagged(new),
            f"|new Workers --window Queen {LEAD_MARK} Lobby design -c {workspace} --json",
        )
        self.assertEqual(
            typed[0],
            f'|send -b block:1 claude --name Lobby\\ design --model opus --session-id {owner} --settings \\{{\\"remoteControlAtStartup\\":false\\}} --permission-mode auto\n\n',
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
                "|send -b block:1 claude --name Lobby\\ design --resume 5e55-1d\n"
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
        Path(f"{self.calls}.host-files/remote/work/.git").mkdir(parents=True)
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--workspace",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        typed = self.recorded("rex").split("\n", 5)[5]
        self.assertRegex(
            typed,
            r'^\|-S studio send -b block:1 cd -- /remote/work && workspace=\$\(cw -C /remote/work new Kid\\ tabs --session (?P<owner>[0-9a-f-]{36})\) && cd -- "\$workspace" && claude --name Kid\\ tabs --model opus --session-id (?P=owner)\n',
        )

    def test_a_workspace_without_a_name_fails_before_anything_starts(self) -> None:
        self.install_rex(self.bin / "rex")
        self.install(self.bin / "cw", 'printf "%s\\n" "$@" > "$CALLS.cw"\n')
        result = self.run_command(
            "spawn-session", str(self.folder), "--workspace", "--model", "opus"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs --name", result.stderr)
        self.assertFalse(Path(f"{self.calls}.cw").exists())
        self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_a_brief_for_another_host_is_copied_there_first(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            str(self.brief),
            "--host=studio",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.briefs().exists())
        sent = self.rex_calls()[5].removeprefix("|-S studio send -b block:1 ")
        typed = shlex.split(sent)
        session = typed[typed.index("--session-id") + 1]
        self.assertRegex(session, UUID)
        self.assertEqual(
            self.rex_calls()[2], f"|-S studio cp {self.brief} :{session}.md"
        )
        self.assertTrue(
            sent.startswith(
                "cd -- /remote/work && mkdir -p ~/.local/state/agents/briefs"
                f" && mv ~/{session}.md ~/.local/state/agents/briefs/ && claude "
            ),
            sent,
        )
        self.assertNotIn("--settings", typed)
        self.briefs().mkdir(parents=True)
        _ = shutil.copy(self.brief, self.briefs() / f"{session}.md")
        self.assert_brief_kept_until_the_session_ends(session, "startup")

    def test_a_resumed_sessions_brief_is_kept_under_its_id(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), str(self.brief), "--resume", "5e55-1d"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.typed_command(), ["claude", "--resume", "5e55-1d"])
        self.assert_brief_kept_until_the_session_ends("5e55-1d", "resume")

    def test_a_brief_for_a_session_without_a_known_id_fails_before_anything_starts(
        self,
    ) -> None:
        for resume in (
            ("--continue",),
            ("--resume",),
            ("--resume", "5e55-1d", "--fork-session"),
        ):
            with self.subTest(resume=resume):
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *resume
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("a brief is kept under its session's id", result.stderr)
                self.assertFalse(self.briefs().exists())
                self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_another_host_needs_rex(self) -> None:
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("--host needs Rex", result.stderr)
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_rex_is_found_inside_its_app_when_it_is_not_on_path(self) -> None:
        app = self.root / "Any Name.app"
        self.install_rex(app / "Contents/Helpers/Any.rex/Contents/MacOS/rex")
        Path(f"{self.calls}.rex-app").write_text(f"{app}\n")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        self.assertIn("|new Workers --window Kid tabs -c ", self.rex_calls()[1])
        self.assert_no_ghostty()

    def test_a_rex_terminal_can_start_a_session_outside_its_own_session(self) -> None:
        self.install_rex(self.bin / "rex")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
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
        result = self.run_command(
            "spawn-session", str(dashed), str(self.brief), "--resume", "4f2a"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("|new Workers --window work -c ", self.rex_calls()[1])
        only_dashes = self.root / "--"
        only_dashes.mkdir()
        result = self.run_command(
            "spawn-session", str(only_dashes), str(self.brief), "--resume", "4f2a"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        started = [call for call in self.rex_calls() if call.startswith("|new ")]
        self.assertIn("|new Workers -c ", started[-1])

    def full_workers(self) -> None:
        self.install_rex(self.bin / "rex")
        self.rex_sessions("Workers", "Projects")
        Path(f"{self.calls}.rex-status").write_text("3\n")
        Path(f"{self.calls}.rex-error").write_text(f"{FULL}\n")

    def test_full_workers_keeps_the_launch_in_workers(self) -> None:
        self.full_workers()
        self.codex_runtime()
        Path(f"{self.calls}.host-files/remote/work/.git").mkdir(parents=True)
        for host in ((), ("--host", "studio")):
            for harness in ("claude", "codex"):
                with self.subTest(host=host, harness=harness):
                    result = self.run_command(
                        "spawn-session",
                        "/remote/work" if len(host) > 0 else str(self.folder),
                        *host,
                        "--harness",
                        harness,
                        "--model",
                        "opus" if harness == "claude" else "gpt",
                        "--name",
                        "Kid tabs",
                        "--lead",
                        "Queen",
                    )
                    self.assertEqual(result.returncode, 3)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(FULL, result.stderr)
                    self.assertIn(
                        "Workers on " + ("studio" if len(host) > 0 else "this Mac"),
                        result.stderr,
                    )
                    self.assertIn("Projects", result.stderr)
                    self.assertIn("other owners", result.stderr)
                    identifier = self.spawns()[-1]["session"]
                    option = "--resume" if harness == "codex" else "--session-id"
                    self.assertIn(f"{option} {identifier}", result.stderr)
                    self.assertIn("window new -s session:workers", self.rex_calls()[-1])
        self.assertEqual(len([c for c in self.rex_calls() if "window new" in c]), 4)
        self.assertFalse(any("send -b" in c for c in self.rex_calls()))
        self.assert_no_ghostty()

    def test_retry_after_full_workers_reuses_the_new_codex_thread(self) -> None:
        self.full_workers()
        self.codex_runtime()
        args = (
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--harness",
            "codex",
            "--effort",
            "high",
            "--name",
            "Kid tabs",
            "--lead",
            "Queen",
        )
        result = self.run_command(*args)
        thread = str(self.spawns()[0]["session"])
        self.assertIn(f"--resume {thread}", result.stderr)
        self.assertEqual(self.runtime_commands(), ["--create"])
        Path(f"{self.calls}.rex-status").write_text("0\n")
        Path(f"{self.calls}.rex-error").write_text("warning\n")
        retry = self.run_command(*args, "--resume", thread)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertIn("warning", retry.stderr)
        self.assertEqual(retry.stdout, "block:2\n")
        self.assertEqual(
            self.runtime_commands(),
            ["--create", "--name", "--client", "--effort", "--event-file"],
        )
        self.assertIn(f"codex resume {thread}", self.recorded("rex"))

    def test_retry_after_full_workers_keeps_the_claude_workspace(self) -> None:
        self.full_workers()
        self.install_cw(self.folder)
        args = (
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--workspace",
            "--name",
            "Lobby",
            "--lead",
            "Queen",
            "--model",
            "opus",
        )
        result = self.run_command(*args)
        session = str(self.spawns()[0]["session"])
        self.assertIn(f"--session-id {session}", result.stderr)
        self.assertEqual(self.recorded("cw").splitlines()[-1], session)
        Path(f"{self.calls}.cw").unlink()
        Path(f"{self.calls}.rex-status").write_text("0\n")
        Path(f"{self.calls}.rex-error").unlink()
        retry = self.run_command(*args, "--session-id", session)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.recorded("cw").splitlines()[-1], session)
        self.assertEqual(self.rex_calls()[-1].count(f"--session-id {session}"), 1)
        self.assert_tagged(session)

    def test_full_workers_never_adds_a_second_id(self) -> None:
        self.full_workers()
        self.codex_runtime()
        for options in (
            ("--name", "Kid tabs", "--model", "opus", "--session-id", "chosen"),
            ("--harness", "codex", "--resume", "existing"),
        ):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *options
                )
                self.assertEqual(result.returncode, 3)
                self.assertEqual(result.stdout, "")
                self.assertIn("Retry the original command in Workers", result.stderr)
                self.assertNotIn("--resume", result.stderr)
                self.assertNotIn("--session-id", result.stderr)
        self.assertFalse(Path(f"{self.calls}.codex-runtime").exists())

    def test_a_resumed_claude_worker_stays_a_resume_when_workers_is_full(self) -> None:
        self.full_workers()
        args = ("spawn-session", str(self.folder), "--resume", "existing")
        result = self.run_command(*args)
        self.assertEqual(result.returncode, 3)
        self.assertIn("Retry the original command in Workers", result.stderr)
        self.assertNotIn("--session-id", result.stderr)
        Path(f"{self.calls}.rex-status").write_text("0\n")
        Path(f"{self.calls}.rex-error").unlink()
        project = self.run_command(*args, "--rex-session", "Projects")
        self.assertEqual(project.returncode, 0, project.stderr)
        self.assertIn("window new -s session:projects", self.rex_calls()[-2])
        self.assert_tagged("existing")

    def test_worker_advice_requires_the_workers_window_limit(self) -> None:
        self.full_workers()
        for group, message in (
            ("Projects", FULL),
            ("Workers", FULL.replace("409", "500")),
            ("Workers", "other conflict (status=409 code=conflict)"),
        ):
            with self.subTest(group=group, message=message):
                Path(f"{self.calls}.rex-error").write_text(f"{message}\n")
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--resume",
                    "existing",
                    "--rex-session",
                    group,
                )
                self.assertEqual(result.returncode, 3)
                self.assertEqual(result.stderr, f"{message}\n")
                self.assertIn(
                    f"window new -s session:{group.lower()}", self.rex_calls()[-1]
                )

    def test_a_failed_rex_tab_never_falls_back_to_ghostty(self) -> None:
        for shared in ((), ("Workers",)):
            with self.subTest(shared=shared):
                self.install_rex(self.bin / "rex")
                self.rex_sessions(*shared)
                Path(f"{self.calls}.rex-status").write_text("3\n")
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    str(self.brief),
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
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

    def assert_refused_before_anything_starts(
        self, result: subprocess.CompletedProcess[str], reason: str
    ) -> None:
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn(reason, result.stderr)
        rex = Path(f"{self.calls}.rex")
        calls = rex.read_text().splitlines() if rex.exists() else []
        trust_check = ("|-S studio whoami --json", HOST_CONFIG_COPY)
        self.assertEqual(
            [
                call
                for call in calls
                if not call.startswith(trust_check)
                and HOST_REPOSITORY_LOOKUP.match(call) is None
            ],
            [],
        )
        self.assert_copies_removed(calls)
        for helper in ("osascript", "claude", "cw", "guard"):
            self.assertFalse(Path(f"{self.calls}.{helper}").exists(), helper)
        self.assertFalse(self.briefs().exists())
        self.assertEqual(self.spawns(), [])

    def test_a_folder_trusted_itself_or_through_a_folder_above_starts(self) -> None:
        self.install_rex(self.bin / "rex")
        deeper = self.folder / "deeper"
        deeper.mkdir()
        link = self.root / "link"
        link.symlink_to(self.folder)
        work = self.folder.resolve()
        for trusted, folder in (
            ({work: True}, self.folder),
            ({work: True}, link),
            ({self.root.resolve(): True, deeper.resolve(): False}, deeper),
        ):
            with self.subTest(folder=folder.name, trusted=trusted):
                self.claude_trusts(self.home / ".claude.json", trusted)
                result = self.run_command(
                    "spawn-session",
                    str(folder),
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "block:1\n")
                self.assertTrue(
                    self.rex_calls()[-1].startswith("|send -b block:1 claude ")
                )

    def test_a_folder_claude_code_would_ask_to_trust_is_refused(self) -> None:
        self.install_rex(self.bin / "rex")
        self.install_cw(self.root / "work-kid-tabs")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        work = self.folder.resolve()
        untrusted = f"Claude Code on this Mac has not trusted {work} or any folder above it, so the new session would wait on its prompt asking whether to trust the folder"
        for trusted, options, reason in (
            ({elsewhere.resolve(): True, work: False}, (), untrusted),
            (
                {self.root.resolve(): True},
                ("--workspace",),
                f"has not trusted {work}, the repository cw makes the session's workspace from, so",
            ),
        ):
            with self.subTest(options=options):
                self.claude_trusts(self.home / ".claude.json", trusted)
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    str(self.brief),
                    "--lead",
                    "Queen",
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                    *options,
                )
                self.assert_refused_before_anything_starts(result, reason)
                self.assertIn(
                    "ask Tyler to start Claude Code there once", result.stderr
                )
        (self.home / ".claude.json").unlink()
        result = self.run_command("spawn-session", str(self.folder), "--lead", "Queen")
        self.assert_refused_before_anything_starts(
            result,
            f"jq could not read {self.home}/.claude.json (exit 2), so whether Claude Code on this Mac trusts {self.folder} is unknown",
        )

    def test_trust_above_a_repository_stops_at_its_root(self) -> None:
        self.install_rex(self.bin / "rex")
        repository = self.root / "repository"
        inside = repository / "inside"
        inside.mkdir(parents=True)
        (repository / ".git").mkdir()
        worktree = self.root / "worktree"
        (worktree / "inside").mkdir(parents=True)
        main = repository.resolve()
        (worktree / ".git").write_text(f"gitdir: {main}/.git/worktrees/worktree\n")
        above, tree = self.root.resolve(), worktree.resolve()
        for folder, trusted, refusal in (
            (repository, main, None),
            (inside, main, None),
            (inside, inside.resolve(), None),
            (worktree, main, None),
            (worktree, tree, None),
            (worktree / "inside", main, None),
            (repository, above, f"has not trusted {main}, so"),
            (
                inside,
                above,
                f"has not trusted {main}/inside or any folder above it in its git repository, {main}, so",
            ),
            (
                worktree,
                above,
                f"has not trusted {tree} or its main checkout, {main}, so",
            ),
        ):
            with self.subTest(folder=folder.name, trusted=trusted.name):
                self.claude_trusts(self.home / ".claude.json", {trusted: True})
                result = self.run_command(
                    "spawn-session",
                    str(folder),
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                )
                if refusal is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn(refusal, result.stderr)

    def test_a_workspace_needs_its_repository_trusted(self) -> None:
        self.install_rex(self.bin / "rex")
        workspace = self.root / "work-kid-tabs"
        workspace.mkdir()
        self.install_cw(workspace)
        (self.folder / ".git").mkdir()
        for trusted, status in ((self.folder, 0), (self.root, 1)):
            with self.subTest(trusted=trusted.name):
                self.claude_trusts(
                    self.home / ".claude.json", {trusted.resolve(): True}
                )
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--workspace",
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                )
                self.assertEqual(result.returncode, status, result.stderr)

    def test_another_hosts_repository_root_is_found_there(self) -> None:
        self.install_rex(self.bin / "rex")
        host_files = Path(f"{self.calls}.host-files")
        (host_files / "remote/work/.git").mkdir(parents=True)
        (host_files / "remote/tree").mkdir()
        (host_files / "remote/tree/.git").write_text(
            "gitdir: /remote/work/.git/worktrees/tree\n"
        )
        for folder, trusted, refusal in (
            ("/remote/work/inside", "/remote/work", None),
            ("/remote/tree", "/remote/work", None),
            (
                "/remote/work",
                "/remote",
                "Claude Code on studio has not trusted /remote/work, so",
            ),
            (
                "/remote/tree",
                "/remote",
                "Claude Code on studio has not trusted /remote/tree or its main checkout, /remote/work, so",
            ),
        ):
            with self.subTest(folder=folder, trusted=trusted):
                self.claude_trusts(self.host_config(), {Path(trusted): True})
                result = self.run_command(
                    "spawn-session",
                    folder,
                    "--host",
                    "studio",
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                )
                if refusal is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn(refusal, result.stderr)
        self.install(
            self.bin / "rex",
            'case "$3" in whoami) echo \'{"account":"tyler"}\' ;; *) echo "Error: timed out" >&2; exit 1 ;; esac\n',
        )
        result = self.run_command(
            "spawn-session",
            "/remote/work",
            "--host",
            "studio",
            "--name",
            "Kid tabs",
            "--model",
            "opus",
        )
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn(
            "Rex could not tell whether /remote/work on studio is a git repository, so whether Claude Code there trusts /remote/work is unknown: Error: timed out",
            result.stderr,
        )

    def test_the_home_folder_is_refused_though_a_folder_above_it_is_trusted(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.claude_trusts(self.home / ".claude.json", {Path("/"): True})
        result = self.run_command(
            "spawn-session", str(self.home), str(self.brief), "--lead", "Queen"
        )
        self.assert_refused_before_anything_starts(
            result,
            f"{self.home} is the home folder on this Mac, where Claude Code asks whether to trust the folder at every start",
        )

    def test_another_host_is_checked_against_its_own_claude_config(self) -> None:
        self.install_rex(self.bin / "rex")
        self.claude_trusts(self.home / ".claude.json", {Path("/"): True})
        for host_trusted, folder, reason in (
            (
                {Path("/remote"): True},
                "/elsewhere/work",
                "Claude Code on studio has not trusted /elsewhere/work or any folder above it",
            ),
            (
                {Path("/"): True},
                "/Users/tyler",
                "/Users/tyler is the home folder on studio",
            ),
            (
                {Path("/"): True},
                "remote/work",
                "--host needs the folder's full path on studio",
            ),
            (
                None,
                "/remote/work",
                "Rex could not copy studio's ~/.claude.json here, so whether Claude Code there trusts /remote/work is unknown",
            ),
        ):
            with self.subTest(folder=folder, host_trusted=host_trusted):
                if host_trusted is None:
                    self.host_config().unlink()
                else:
                    self.claude_trusts(self.host_config(), host_trusted)
                result = self.run_command(
                    "spawn-session",
                    folder,
                    str(self.brief),
                    "--host",
                    "studio",
                    "--lead",
                    "Queen",
                )
                self.assert_refused_before_anything_starts(result, reason)

    def test_a_brief_and_the_callers_own_settings_both_reach_the_session(
        self,
    ) -> None:
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
            "--settings",
            '{"model":"sonnet"}',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        typed = self.typed_command()
        self.assertEqual(
            typed[:8],
            [
                "claude",
                "--name",
                "Kid tabs",
                "--model",
                "opus",
                "--settings",
                '{"model":"sonnet"}',
                "--session-id",
            ],
        )
        self.assertEqual(len(typed), 9)
        self.assert_brief_kept_until_the_session_ends(typed[8], "startup")

    def typed_command(self) -> list[str]:
        return shlex.split(self.recorded("osascript").splitlines()[2])

    def test_a_lead_records_whether_it_started_a_worker(self) -> None:
        self.caller(CLAUDE_PID, "Queen")
        spawned = self.state / "spawned-sessions.jsonl"
        for name, worker in (
            ("Kid tabs", True),
            ("Queen", False),
            ("Big Boss", False),
            ("Bossman", False),
            ("Bossman Pro", False),
        ):
            with self.subTest(name=name):
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--name",
                    name,
                    "--model",
                    "opus",
                    CLAUDE_PID=CLAUDE_PID,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                typed = self.typed_command()
                self.assertEqual(
                    typed[:6],
                    ["claude", "--name", name, "--model", "opus", "--session-id"],
                )
                self.assertEqual(
                    typed[7:],
                    [*OFF_THE_PHONE, "--permission-mode", "auto"] if worker else [],
                )
                session = typed[6]
                marked = f'{{"session":"{session}","worker":true,'
                self.assertEqual(
                    spawned.read_text().splitlines()[-1].startswith(marked), worker
                )
                spawner = {
                    "sessionId": f"session-of-{CLAUDE_PID}",
                    "harness": "claude",
                    "name": "Queen",
                    "cwd": "/Code/Queen",
                }
                expected: dict[str, object] = {"session": session, "spawner": spawner}
                if worker:
                    expected["worker"] = True
                self.assertEqual(self.spawns()[-1], expected)

    def test_only_a_new_worker_without_a_permission_mode_gets_auto_mode(self) -> None:
        self.caller(CLAUDE_PID, "Queen")
        for options in (
            ("--permission-mode", "plan"),
            ("--permission-mode=bypassPermissions",),
            ("--dangerously-skip-permissions",),
            ("--resume", "4f2a"),
        ):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                    *options,
                    CLAUDE_PID=CLAUDE_PID,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("auto", self.typed_command())

    def test_a_worker_stays_off_the_phone_unless_tyler_talks_to_it(self) -> None:
        self.caller(CLAUDE_PID, "Queen")
        for name, given, settings in (
            ("Kid tabs", (), {"remoteControlAtStartup": False}),
            (
                "Kid tabs",
                ("--settings", '{"model":"sonnet"}'),
                {"remoteControlAtStartup": False, "model": "sonnet"},
            ),
            (
                "Kid tabs",
                ('--settings={"remoteControlAtStartup":true}',),
                {"remoteControlAtStartup": True},
            ),
            ("Rook", (), None),
            ("Rook", ("--settings", '{"model":"sonnet"}'), {"model": "sonnet"}),
        ):
            with self.subTest(name=name, given=given):
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--name",
                    name,
                    "--model",
                    "opus",
                    *given,
                    CLAUDE_PID=CLAUDE_PID,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                typed = self.typed_command()
                self.assertEqual(
                    typed.count("--settings"), 0 if settings is None else 1
                )
                if settings is not None:
                    self.assertEqual(
                        cast(
                            "dict[str, object]",
                            json.loads(typed[typed.index("--settings") + 1]),
                        ),
                        settings,
                    )

    def test_a_session_no_lead_started_leaves_no_record(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), "--name", "Kid tabs", "--model", "opus"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.typed_command(), ["claude", "--name", "Kid tabs", "--model", "opus"]
        )
        self.assertEqual(self.spawns(), [])
        self.assertEqual(self.recorded("leads"), "is-lead Kid tabs\n")

    def assert_only_lead_starters_pass(self, cases: tuple[GuardCase, ...]) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        rex_calls = Path(f"{self.calls}.rex")
        runtime_calls = Path(f"{self.calls}.codex-runtime")
        for harness, caller, options, refusal in cases:
            with self.subTest(
                harness=harness,
                caller=caller.get("name", caller["actorKind"]),
                options=options,
            ):
                self.actor(caller)
                rex_calls.unlink(missing_ok=True)
                runtime_calls.unlink(missing_ok=True)
                before = len(self.spawns())
                result = self.run_command(
                    "spawn-session", str(self.folder), "--harness", harness, *options
                )
                if refusal is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    continue
                self.assertEqual(result.returncode, 1)
                self.assertIn(refusal, result.stderr)
                self.assertEqual(len(self.spawns()), before)
                self.assertFalse(runtime_calls.exists())
                self.assertFalse(rex_calls.exists())

    def test_only_tyler_a_lead_or_his_own_session_may_start_one_under_a_leads_name(
        self,
    ) -> None:
        def named(name: str) -> tuple[str, ...]:
            return ("--name", name)

        self.assert_only_lead_starters_pass(
            (
                ("claude", WORKER, named("Queen"), "Queen is a lead's name"),
                ("claude", WORKER, named("Big Boss"), "Big Boss is a lead's name"),
                (
                    "claude",
                    WORKER,
                    named("Bossman Pro"),
                    "Bossman Pro is a lead's name",
                ),
                (
                    "claude",
                    WORKER,
                    (*named("Queen"), "--resume", "worker-session"),
                    "Queen is a lead's name",
                ),
                ("claude", UNKNOWN, named("Queen"), "Queen is a lead's name"),
                ("claude", WORKER, (*named("Decision queue"), "--model", "opus"), None),
                ("claude", LEAD, named("Queen"), None),
                ("claude", LEAD, (*named("Queen"), "--resume", "lead-session"), None),
                ("claude", BIG_BOSS, named("Bossman Pro"), None),
                ("claude", HUMAN, named("Queen"), None),
                ("codex", WORKER, named("Queen"), "Queen is a lead's name"),
                (
                    "codex",
                    UNKNOWN,
                    named("Bossman Pro"),
                    "Bossman Pro is a lead's name",
                ),
                ("codex", WORKER, named("Decision queue"), None),
                ("codex", LEAD, named("Queen"), None),
                ("codex", BIG_BOSS, named("Queen"), None),
                ("codex", HUMAN, named("Queen"), None),
            )
        )

    def test_only_tyler_a_lead_or_his_own_session_may_resume_a_leads_session(
        self,
    ) -> None:
        lead_session = "session lead-session is a lead's"
        unreadable = "leads could not read session missing-session"
        self.assert_only_lead_starters_pass(
            (
                ("claude", WORKER, ("--resume", "lead-session"), lead_session),
                (
                    "claude",
                    WORKER,
                    ("--resume", "big-boss-session"),
                    "session big-boss-session is a lead's",
                ),
                (
                    "claude",
                    WORKER,
                    ("--resume=lead-session", "--fork-session"),
                    lead_session,
                ),
                (
                    "claude",
                    WORKER,
                    (
                        "--name",
                        "Kid tabs",
                        "--model",
                        "opus",
                        "--resume",
                        "lead-session",
                    ),
                    lead_session,
                ),
                ("claude", WORKER, ("--resume", "missing-session"), unreadable),
                ("claude", WORKER, ("--continue",), "--continue names no session"),
                ("claude", WORKER, ("--resume",), "--resume alone names no session"),
                ("claude", UNKNOWN, ("--resume", "lead-session"), lead_session),
                ("claude", WORKER, ("--resume", "worker-session"), None),
                ("claude", LEAD, ("--resume", "lead-session"), None),
                ("claude", BIG_BOSS, ("--continue",), None),
                ("claude", HUMAN, ("--resume", "missing-session"), None),
                ("codex", WORKER, ("--resume", "lead-session"), lead_session),
                (
                    "codex",
                    WORKER,
                    ("--resume", "bound-session"),
                    "session bound-session is a lead's",
                ),
                ("codex", WORKER, ("--resume", "missing-session"), unreadable),
                (
                    "codex",
                    WORKER,
                    ("--name", "Queen", "--resume", "worker-session"),
                    "Queen is a lead's name",
                ),
                ("codex", WORKER, ("--resume", "worker-session"), None),
                ("codex", LEAD, ("--resume", "bound-session"), None),
            )
        )

    def test_a_resumed_session_is_read_on_its_own_host_in_its_own_harness(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.actor(WORKER)
        for harness, session, refused in (
            ("claude", "lead-session", True),
            ("codex", "worker-session", False),
        ):
            with self.subTest(harness=harness):
                Path(f"{self.calls}.on-host").unlink(missing_ok=True)
                result = self.run_command(
                    "spawn-session",
                    "/remote/work",
                    "--host",
                    "studio",
                    "--harness",
                    harness,
                    "--resume",
                    session,
                )
                self.assertEqual(result.returncode, 1 if refused else 0, result.stderr)
                self.assertEqual(
                    self.recorded("on-host"),
                    f"studio leads identity {session} --harness {harness}\n",
                )

    def test_a_callers_own_settings_without_a_brief_are_left_alone(self) -> None:
        for settings in (
            ("--settings", '{"model":"sonnet"}'),
            ('--settings={"model":"sonnet"}',),
        ):
            with self.subTest(settings=settings):
                result = self.run_command(
                    "spawn-session",
                    str(self.folder),
                    "--name",
                    "Kid tabs",
                    "--model",
                    "opus",
                    *settings,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.typed_command(),
                    ["claude", "--name", "Kid tabs", "--model", "opus", *settings],
                )

    def test_a_failed_lead_check_fails_before_anything_starts(self) -> None:
        self.install(self.leads, "exit 3\n")
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--name",
            "Kid tabs",
            "--model",
            "opus",
            "--lead",
            "Queen",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("leads is-lead exited 3", result.stderr)
        self.assertEqual(self.spawns(), [])
        self.assertFalse(Path(f"{self.calls}.osascript").exists())

    def test_a_session_tyler_ended_is_never_resumed(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        ended = self.home / ".local/share/agents/current/ended"
        ended.mkdir()
        (ended / "ended-session").write_text("Tyler ended this one.\n")
        for options in (
            ("--resume", "ended-session"),
            ("--resume=ended-session", "--name", "Queen"),
            ("--resume", "ended-session", "--harness", "codex"),
        ):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 1)
                self.assertIn("not resumed. Tyler ended this one.", result.stderr)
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

    def codex_runtime(self) -> None:
        self.install(
            self.leads.with_name("codex-send"),
            'printf "%s\\n" "$@" >> "$CALLS.codex-runtime"\n'
            'case "$1" in\n'
            '  --create|--create-worker) echo \'{"threadId":"00000000-0000-0000-0000-000000000001"}\' ;;\n'
            '  --event-file) [ -r "$4" ] || exit 3\n'
            '    kept="$CALLS.events/$2/$3"; mkdir -p "${kept%/*}"\n'
            '    [ ! -e "$kept" ] || cmp -s "$4" "$kept" || { echo "Event key already has a different message" >&2; exit 75; }\n'
            '    [ -e "$kept" ] || cat "$4" >> "$CALLS.delivered"\n'
            '    cp "$4" "$kept"; echo "accepted $2 event" ;;\n'
            '  --client) echo "{}" ;;\n'
            '  --effort) echo "{}" ;;\n'
            '  --name) echo "{}" ;;\n'
            "  *) exit 2 ;;\n"
            "esac\n",
        )

    def job_sender(self) -> None:
        self.install(
            self.bin / "agent-send",
            """printf '%s\\n' "$*" >> "$CALLS.sends"
[ "$1" = --key ] && [ "$3" = "$CODEX_THREAD_ID" ] || exit 2
[ ! -e "$CALLS.offline" ] || exit 75
if [ -e "$CALLS.$2" ]; then
  [ "$(cat "$CALLS.$2")" = "$4" ] || exit 5
  echo "consumed $3 receipt"
else
  echo "$4" > "$CALLS.$2"
  echo "$4" >> "$CALLS.job-events"
  [ ! -e "$CALLS.lost" ] || exit 75
  echo "accepted $3 receipt"
fi
""",
        )
        self.install(self.bin / "agent-ledger", 'echo "$*" >> "$CALLS.feedback"\n')

    def run_job(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return self.run_command(
            "codex-job",
            *arguments,
            CODEX_THREAD_ID="00000000-0000-0000-0000-000000000001",
        )

    def test_job_retries_the_same_notice_without_repeating_work(self) -> None:
        self.job_sender()
        Path(f"{self.calls}.lost").touch()
        result = self.run_job(
            "build",
            "sh",
            "-ec",
            'echo ran >> "$CALLS.work"; echo "$1"; exit 7',
            "sh",
            "one argument",
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        first, second = self.recorded("sends").splitlines()
        self.assertEqual(first, second)
        key = first.split()[1]
        attempt = key.removeprefix("job-")
        self.assertRegex(attempt, r"^build\.[a-z0-9_]{8}$")
        retry = self.run_job("--notify", attempt)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.recorded("sends").splitlines(), [first] * 3)
        self.assertEqual(self.recorded("work"), "ran\n")
        self.assertEqual(len(self.recorded("job-events").splitlines()), 1)
        again = self.run_job("build", "true")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn(attempt, again.stderr)
        self.assertEqual(len(self.recorded("job-events").splitlines()), 2)
        other = self.run_command(
            "codex-job",
            "--notify",
            attempt,
            CODEX_THREAD_ID="00000000-0000-0000-0000-000000000002",
        )
        self.assertNotEqual(other.returncode, 0)
        self.assertNotEqual(self.run_job("--notify", f"../{attempt}").returncode, 0)
        self.assertEqual(len(self.recorded("sends").splitlines()), 5)

    def test_failed_delivery_keeps_the_job_status_and_reports_the_attempt(self) -> None:
        self.job_sender()
        Path(f"{self.calls}.offline").touch()
        for code in (0, 7):
            result = self.run_job(
                "test", "sh", "-ec", f"echo evidence >&2; exit {code}"
            )
            self.assertEqual(result.returncode, code, result.stderr)
            first = result.stderr.splitlines()[0]
            attempt = first.split()[1]
            log = Path(first.split(" log ", 1)[1])
            self.assertEqual(log.read_text(), "evidence\n")
            self.assertEqual(log.with_name("exit").read_text(), f"{code}\n")
            self.assertIn(attempt.split(".")[1], self.recorded("feedback"))
            self.assertNotIn(str(self.home), self.recorded("feedback"))
        self.assertEqual(len(self.recorded("sends").splitlines()), 4)

    def test_job_reports_launch_and_signal_failures_and_leaves_ci_wait_alone(
        self,
    ) -> None:
        self.job_sender()
        self.assertEqual(self.run_job("check", "missing-command").returncode, 127)
        self.assertEqual(
            self.run_job("check", "sh", "-c", "kill -TERM $$").returncode, 143
        )
        self.assertNotEqual(self.run_job("check", "ci-wait", "HEAD").returncode, 0)
        self.assertNotEqual(self.run_job("../escape", "true").returncode, 0)
        launch, signal = self.recorded("job-events").splitlines()
        self.assertIn(" exited 127. Log ", launch)
        self.assertIn(" exited 143. Log ", signal)

    def test_codex_peer_receives_a_tool_brief_without_a_typed_user_prompt(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        (self.home / ".claude.json").unlink()
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--harness",
            "codex",
            "--name",
            "Decision queue",
            "--lead",
            "Bossman Pro",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "block:1\n")
        thread = "00000000-0000-0000-0000-000000000001"
        runtime = self.recorded("codex-runtime").splitlines()
        self.assertEqual(runtime[:3], ["--create", str(self.folder), "Decision queue"])
        self.assertEqual(runtime[3:5], ["--client", thread])
        self.assertEqual(runtime[5:7], ["--event-file", thread])
        brief = (self.briefs() / f"{thread}.md").read_text()
        self.assertTrue(brief.startswith("Do the thing.\n\n"), brief)
        self.job_sender()
        self.install(self.bin / "heavy", 'exec "$@"\n')
        self.install(self.root / "check", "echo work; exit 7\n")
        example = next(
            part for part in brief.split("\x60") if part.startswith("codex-job ")
        )
        ran = self.run_command(
            "zsh",
            "-ec",
            'cd "$1"; ' + example,
            "zsh",
            str(self.root),
            CODEX_THREAD_ID=thread,
        )
        self.assertEqual(ran.returncode, 7, ran.stderr)
        attempt = ran.stderr.splitlines()[0].split()[1]
        log = self.state / "jobs" / thread / attempt / "output.log"
        self.assertEqual(log.read_text(), "work\n")
        self.assertEqual(
            self.recorded("job-events"), f"codex-job {attempt} exited 7. Log {log}\n"
        )
        self.assertEqual(
            self.recorded("sends"),
            f"--key job-{attempt} {thread} {self.recorded('job-events')}",
        )
        self.assertEqual(self.recorded("delivered"), brief)
        self.assertIn(f"|send -b block:1 codex resume {thread}", self.recorded("rex"))
        self.assert_tagged(thread)
        self.assertNotIn("Do the thing", self.recorded("rex"))
        self.assertEqual(
            self.spawns(),
            [
                {
                    "session": thread,
                    "worker": True,
                    "spawner": {"name": "Bossman Pro", "harness": "claude"},
                }
            ],
        )

    def run_codex(self, name: str, *options: str) -> subprocess.CompletedProcess[str]:
        return self.run_command(
            "spawn-session",
            str(self.folder),
            "--harness",
            "codex",
            "--name",
            name,
            *options,
        )

    def test_a_codex_spawn_names_its_native_starter_and_whether_it_is_a_worker(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        self.actor(
            {
                "actorKind": "agent",
                "sessionId": "claude-queen",
                "harness": "claude",
                "name": "Queen",
                "cwd": "/Code/Queen",
                "owner": "Queen",
                "registeredLead": "Queen",
            }
        )
        thread = "00000000-0000-0000-0000-000000000001"
        starter = {
            "sessionId": "claude-queen",
            "harness": "claude",
            "name": "Queen",
            "cwd": "/Code/Queen",
        }
        for name, options, worker, spawner in (
            ("Decision queue", (), True, starter),
            ("Queen", (), False, starter),
            ("Big Boss", (), False, starter),
            ("Bossman Pro", (), False, starter),
            (
                "Decision queue",
                ("--lead", "Bossman Pro"),
                True,
                starter | {"name": "Bossman Pro"},
            ),
        ):
            with self.subTest(name=name, options=options):
                result = self.run_codex(name, *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.spawns()[-1],
                    {"session": thread, "worker": worker, "spawner": spawner},
                )
                self.assertEqual(
                    self.runtime_commands()[-1],
                    "--create-worker" if worker else "--create",
                )

    def test_a_codex_session_a_person_starts_without_a_lead_leaves_no_record(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_codex("Decision queue")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.runtime_commands(), ["--create"])
        self.assertEqual(self.spawns(), [])
        self.assertEqual(self.recorded("leads"), "actor\nis-lead Decision queue\n")

    def test_a_failed_codex_caller_or_lead_check_fails_before_a_thread_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        for leads, message in (
            (
                "echo 'no live session runs this' >&2\nexit 4\n",
                "no live session runs this",
            ),
            (
                '[ "$1" = actor ] && echo \'{"actorKind":"human"}\' && exit 0\nexit 3\n',
                "leads is-lead exited 3",
            ),
        ):
            with self.subTest(message=message):
                self.install(self.leads, leads)
                result = self.run_codex("Decision queue", "--lead", "Queen")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(Path(f"{self.calls}.codex-runtime").exists())
                self.assertEqual(self.spawns(), [])

    def test_resuming_codex_preserves_its_exact_session_and_creates_none(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--harness",
            "codex",
            "--resume",
            "existing-session",
            "--name",
            "Decision queue",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("codex resume existing-session", self.recorded("rex"))
        self.assert_tagged("existing-session")
        self.assertEqual(
            self.recorded("codex-runtime").splitlines(),
            ["--name", "existing-session", "Decision queue"],
        )
        self.assertEqual(
            self.recorded("leads"),
            "identity existing-session --harness codex\nis-lead Kid tabs\nis-lead Decision queue\n",
        )
        self.assertEqual(self.spawns(), [])

    def runtime_commands(self) -> list[str]:
        return [
            line
            for line in self.recorded("codex-runtime").splitlines()
            if line.startswith("--")
        ]

    def test_a_new_codex_thread_gets_its_effort_once_its_tab_attaches(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_codex("Partner", "--effort", "xhigh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.recorded("codex-runtime").splitlines()[3:],
            [
                "--client",
                "00000000-0000-0000-0000-000000000001",
                "--effort",
                "00000000-0000-0000-0000-000000000001",
                "xhigh",
            ],
        )
        self.assertNotIn(" -p ", self.recorded("rex"))

    def test_a_resumed_codex_thread_is_moved_to_the_effort_with_its_context(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_codex("Partner", "--resume", "old", "--effort=ultra")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.recorded("codex-runtime").splitlines(),
            ["--name", "old", "Partner", "--client", "old", "--effort", "old", "ultra"],
        )
        self.assertIn("codex resume old", self.recorded("rex"))

    def test_a_codex_effort_lands_before_the_brief_and_after_the_tab_attaches(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--harness",
            "codex",
            "--name",
            "Partner",
            "--effort",
            "high",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.runtime_commands(),
            ["--create", "--client", "--effort", "--event-file"],
        )

    def test_a_codex_brief_waits_for_the_tab_to_attach(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            str(self.brief),
            "--harness",
            "codex",
            "--name",
            "Partner",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.runtime_commands(), ["--create", "--client", "--event-file"]
        )

    def test_an_effort_a_harness_does_not_take_fails_before_anything_starts(
        self,
    ) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        for options, message in (
            (("--harness", "codex", "--effort", "extreme"), "not extreme"),
            (("--harness", "codex", "--effort=Ultra"), "not Ultra"),
            (("--harness", "claude", "--effort", "ultra"), "not ultra"),
            (("--harness", "claude", "--effort=ultra"), "not ultra"),
        ):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
        self.assertFalse(Path(f"{self.calls}.codex-runtime").exists())
        self.assertFalse(Path(f"{self.calls}.rex").exists())

    def test_a_claude_effort_reaches_claude_unchanged(self) -> None:
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--name",
            "Partner",
            "--effort",
            "xhigh",
            "--model",
            "opus",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        _, *arguments = shlex.split(self.recorded("osascript").splitlines()[2])
        self.assertEqual(arguments[arguments.index("--effort") + 1], "xhigh")

    def test_every_brief_to_a_resumed_codex_session_is_delivered(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        briefs = (
            "Start here.\n",
            "Now do this instead.\n",
            "Carry on.\n",
            "Carry on.\n",
        )
        for text in briefs:
            _ = self.brief.write_text(text)
            result = self.run_command(
                "spawn-session",
                str(self.folder),
                str(self.brief),
                "--harness",
                "codex",
                "--resume",
                "worker-session",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        delivered = self.recorded("delivered")
        self.assertEqual(delivered.count("codex-job check heavy ./check"), len(briefs))
        self.assertEqual(
            [line for line in delivered.splitlines() if f"{line}\n" in briefs],
            [brief.strip() for brief in briefs],
        )

    def test_a_new_claude_worker_without_a_model_is_refused(self) -> None:
        self.install_rex(self.bin / "rex")
        self.codex_runtime()
        for options in (
            ("--name", "Kid tabs"),
            ("--name", "Kid tabs", "--effort", "high"),
            ("--name", "Kid tabs", "--model"),
            ("--name", "Kid tabs", "--model="),
        ):
            with self.subTest(options=options):
                result = self.run_command(
                    "spawn-session", str(self.folder), str(self.brief), *options
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(
                    "a new Claude worker needs --model, such as --model opus",
                    result.stderr,
                )
                self.assertFalse(self.briefs().exists())
        self.assertFalse(Path(f"{self.calls}.rex").exists())
        self.assertEqual(self.spawns(), [])
        for options in (
            ("--name", "Kid tabs", "--model=sonnet"),
            ("--name", "Queen"),
            ("--name", "Kid tabs", "--resume", "worker-session"),
            ("--name", "Kid tabs", "--harness", "codex"),
        ):
            with self.subTest(options=options):
                result = self.run_command("spawn-session", str(self.folder), *options)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_claude_session_already_running_on_its_host_is_not_resumed(self) -> None:
        self.install_rex(self.bin / "rex")
        for folder, session, options, where in (
            (str(self.folder), "running-session", (), "on this Mac"),
            (str(self.folder), "running-lead", ("--name", "Queen"), "on this Mac"),
            ("/remote/work", "running-session", ("--host", "studio"), "on studio"),
        ):
            for resume in (("--resume", session), (f"--resume={session}",)):
                with self.subTest(resume=resume, where=where):
                    result = self.run_command(
                        "spawn-session", folder, str(self.brief), *resume, *options
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(
                        f"Session {session} is already running {where}", result.stderr
                    )
        self.assertFalse(self.briefs().exists())
        self.assertFalse(any("send" in call for call in self.rex_calls()))
        result = self.run_command(
            "spawn-session",
            str(self.folder),
            "--resume",
            "running-session",
            "--fork-session",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_unknown_harness_fails_before_starting_any_session(self) -> None:
        result = self.run_command(
            "spawn-session", str(self.folder), "--harness", "unknown"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported harness unknown", result.stderr)
        self.assertEqual(self.spawns(), [])

    def test_codex_worker_context_comes_from_its_profile_even_without_a_brief(
        self,
    ) -> None:
        setup = self.home / ".local/share/dotfiles/current/scripts/setup"
        setup.mkdir(parents=True, exist_ok=True)
        until = setup / "codex-worker-until"
        _ = until.write_text("4102444800\n")
        profile = self.home / ".codex/worker-probe.config.toml"
        profile.parent.mkdir(exist_ok=True)
        profile.symlink_to(REPOSITORY / "scripts/setup/codex-worker.config.toml")
        for source in ("startup", "resume", "compact"):
            event = {"session_id": "probe", "source": source}
            code, output = self.run_hook("context", event)
            self.assertEqual(code, 0, output)
            self.assertIn("commit-own, git push and heavy", output)
            self.assertIn("require_escalated", output)
            self.assertNotIn("Environment Profile", output)
            self.assertEqual(
                self.run_hook("context", event | {"agent_id": "child"}), (0, "")
            )
        self.briefs().mkdir(parents=True)
        _ = (self.briefs() / "probe.md").write_text("Fix pages")
        code, output = self.run_hook("context", {"session_id": "probe"})
        self.assertEqual(code, 0, output)
        self.assertIn("require_escalated", output)
        self.assertIn("Fix pages", output)
        _ = until.write_text("1\n")
        code, output = self.run_hook("context", {"session_id": "probe"})
        self.assertEqual(code, 0, output)
        self.assertNotIn("require_escalated", output)
        self.assertIn("Fix pages", output)

    def test_codex_resume_and_compaction_restore_the_saved_brief_without_a_wake(
        self,
    ) -> None:
        self.briefs().mkdir(parents=True)
        saved = self.briefs() / "worker.md"
        _ = saved.write_text("The original complete brief.\n")
        for source in ("startup", "resume", "compact", "clear"):
            with self.subTest(source=source):
                code, output = self.run_hook(
                    "context", {"session_id": "worker", "source": source}
                )
                self.assertEqual(code, 0, output)
                hook = cast("dict[str, object]", json.loads(output))
                self.assertIn("The original complete brief.", str(hook))
                self.assertIn("not words from Tyler", str(hook))
                self.assertTrue(saved.exists())

    def test_codex_child_startup_does_not_inherit_a_parent_brief_as_its_own(
        self,
    ) -> None:
        self.briefs().mkdir(parents=True)
        _ = (self.briefs() / "parent.md").write_text("Parent lead duties.\n")
        code, output = self.run_hook(
            "context", {"session_id": "parent", "agent_id": "child"}
        )
        self.assertEqual(code, 0, output)
        self.assertEqual(output, "")

    def test_codex_raw_bossman_startup_restores_registration_context_and_brief(
        self,
    ) -> None:
        role = self.home / "Code/agents/bossman"
        role.mkdir(parents=True)
        supervisor = self.leads.with_name("relief-alerts")
        context = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "Existing default owner retained; native observation pending.",
            }
        }
        self.install(
            supervisor,
            "cat > \"$HOME/runtime-request.json\"\nprintf '%s\\n' "
            + shlex.quote(json.dumps(context))
            + "\n",
        )
        self.briefs().mkdir(parents=True)
        _ = (self.briefs() / "raw.md").write_text("The entire supervisor brief.\n")
        for source in ("startup", "resume", "compact"):
            code, output = self.run_hook(
                "context", {"session_id": "raw", "source": source}, cwd=role
            )
            self.assertEqual(code, 0, output)
            hook = cast("dict[str,object]", json.loads(output))
            self.assertIn("Existing default owner retained", str(hook))
            self.assertIn("The entire supervisor brief.", str(hook))
        code, output = self.run_hook(
            "context", {"session_id": "raw", "agent_id": "child"}, cwd=role
        )
        self.assertEqual((code, output), (0, ""))

    def test_codex_outside_the_role_folder_does_not_start_a_supervisor(self) -> None:
        self.install(self.leads.with_name("relief-alerts"), "exit 99\n")
        self.assertEqual(
            self.run_hook("context", {"session_id": "ordinary"}, cwd=self.folder),
            (0, ""),
        )


if __name__ == "__main__":
    unittest.main()
