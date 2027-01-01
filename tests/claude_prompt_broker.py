# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import IO, TYPE_CHECKING, cast, final, override

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

REPOSITORY = Path(__file__).resolve().parents[1]
BROKER = REPOSITORY / "scripts" / "bin" / "claude-prompt-broker.sh"
SESSION = "5a014de1-090b-4ca8-bae3-2ddea65b6331"
HELD_COMMAND = {"command": "touch marker", "description": "Make a marker"}
QUESTION = {
    "questions": [
        {"question": "Which cut?", "options": [{"label": "Short"}, {"label": "Long"}]}
    ]
}
CARD_MESSAGE = "This question became a card."
FAKE_DIALOGS = """#!/bin/sh
echo "$*" >> "$FAKE/calls"
case "$1" in
  open) cat > "$FAKE/opening.json" && mv "$FAKE/opening.json" "$FAKE/opened.json" ;;
  convert) cat "$FAKE/convert" 2>/dev/null ;;
esac
"""
OTHER_COMMAND = {"command": "touch other", "description": "Make another marker"}
DEADLINE_SECONDS = 60.0
PAUSED_ONCE = """\
(while kill -CONT $$ 2>/dev/null; do sleep 0.05; done) >/dev/null 2>&1 &
kill -STOP $$
"""
LOOP = "while kill -0 $PPID 2>/dev/null && "
QUICK_POLLS = {
    "read -r -t 1 answer": "read -r -t 0.05 answer",
    "zselect -t 100": "zselect -t 5",
    LOOP: f"while print -n . >> $FAKE/polls && {LOOP.removeprefix('while ')}",
}
ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow"},
    }
}
parse_json: Callable[[str], object] = json.loads


def quick_broker() -> str:
    source = BROKER.read_text()
    for slow, quick in QUICK_POLLS.items():
        if slow not in source:
            raise ValueError(f"the broker no longer has {slow!r}")
        source = source.replace(slow, quick)
    return source


def tool_use(
    use_id: str, tool_input: Mapping[str, object], name: str = "Bash"
) -> dict[str, object]:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    return {"type": "assistant", "message": {"role": "assistant", "content": [block]}}


def tool_result(use_id: str) -> dict[str, object]:
    block = {"type": "tool_result", "tool_use_id": use_id, "content": "done"}
    return {"type": "user", "message": {"role": "user", "content": [block]}}


def append(transcript: Path, *entries: dict[str, object]) -> None:
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("a") as lines:
        lines.writelines(
            json.dumps(entry, separators=(",", ":")) + "\n" for entry in entries
        )


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_if_alive(pid: int) -> None:
    if alive(pid):
        os.kill(pid, signal.SIGKILL)


@final
class BrokerTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ended, self.running = os.pipe()
        self.addCleanup(self.wait_for_every_child)
        self.state = root / "home" / ".local" / "state" / "agents"
        self.held = self.state / "claude-prompts"
        self.transcript = root / "projects" / f"{SESSION}.jsonl"
        self.fake = root / "fake"
        self.fake.mkdir()
        tools = (
            root
            / "home"
            / ".local"
            / "share"
            / "agents"
            / "current"
            / "bossman"
            / "bin"
        )
        tools.mkdir(parents=True)
        self.tools = tools
        self.broker = self.fake / "broker.sh"
        (root / "codex_review.py").symlink_to(REPOSITORY / "scripts/codex_review.py")
        self.broker.write_text(quick_broker())
        self.broker.chmod(0o755)
        holder = f'[ -e "$FAKE/no-lead" ] || cat "$FAKE/holder" 2>/dev/null || echo \'{os.getpid()} Bossman\''
        (tools / "leads").write_text(
            '#!/bin/sh\nif [ "$1" = hook-session ]; then\n'
            '  printf "%s\\n" "$*" >> "$FAKE/mapping-calls"\n'
            '  [ ! -f "$FAKE/mapping-unavailable" ] || exit 75\n'
            '  if [ -f "$FAKE/own-session" ]; then cat "$FAKE/own-session"; else printf "%s\\n" "$2"; fi\n'
            '  exit\nfi\nprintf "%s\\n" "$*" >> "$FAKE/holder-calls"\n'
            f"{holder}\n"
        )
        (tools / "dialogs").write_text(FAKE_DIALOGS)
        for tool in tools.iterdir():
            tool.chmod(0o755)
        self.state.mkdir(parents=True)
        self.environment = {
            **os.environ,
            "HOME": str(root / "home"),
            "FAKE": str(self.fake),
        }

    def request(self, agent: str | None = None, *, question: bool = False) -> str:
        fields = {
            "session_id": SESSION,
            "transcript_path": str(self.transcript),
            "hook_event_name": "PermissionRequest",
            "tool_name": "AskUserQuestion" if question else "Bash",
            "tool_input": QUESTION if question else HELD_COMMAND,
        }
        return json.dumps(fields | ({} if agent is None else {"agent_id": agent}))

    def wait_for_every_child(self) -> None:
        os.close(self.running)
        ending = select.poll()
        ending.register(self.ended)
        ended = ending.poll(DEADLINE_SECONDS * 1000)
        os.close(self.ended)
        self.assertNotEqual(ended, [], "a child of the broker never ended")

    def start(self, *arguments: str) -> subprocess.Popen[str]:
        broker = subprocess.Popen(
            [self.broker, *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=self.environment,
            pass_fds=(self.running,),
            text=True,
        )
        self.addCleanup(self.end, broker)
        return broker

    def hold(self, agent: str | None = None) -> subprocess.Popen[str]:
        broker = self.start()
        _ = cast("IO[str]", broker.stdin).write(self.request(agent))
        cast("IO[str]", broker.stdin).close()
        self.held_prompt()
        return broker

    def polls(self) -> int:
        return (self.fake / "polls").stat().st_size

    def stays_held(self, broker: subprocess.Popen[str]) -> None:
        enough = self.polls() + 2
        deadline = time.monotonic() + DEADLINE_SECONDS
        while self.polls() < enough and broker.poll() is None:
            self.assertLess(time.monotonic(), deadline, "the broker stopped polling")
            time.sleep(0.01)
        self.assertIsNone(broker.poll())

    def end(self, broker: subprocess.Popen[str]) -> None:
        if broker.poll() is None:
            broker.kill()
        _ = broker.communicate()

    def held_prompt(self) -> Path:
        deadline = time.monotonic() + DEADLINE_SECONDS
        while len(held := self.holding()) == 0:
            self.assertLess(time.monotonic(), deadline, "the broker never held it")
            time.sleep(0.05)
        return held[0]

    def holding(self) -> list[Path]:
        return [
            fifo
            for fifo in self.held.glob("*.fifo")
            if fifo.with_suffix(".json").exists()
        ]

    def released(self, broker: subprocess.Popen[str]) -> str:
        output, _ = broker.communicate(timeout=DEADLINE_SECONDS)
        self.assertEqual(broker.returncode, 0)
        self.assertEqual(list(self.held.iterdir()), [])
        if (self.fake / "opened.json").exists():
            self.assertIn(f"close {self.prompt_id()}", self.closing_calls())
        return output

    def test_a_dialog_answered_by_hand_ends_the_hold_without_a_decision(self) -> None:
        append(self.transcript, tool_use("toolu_held", HELD_COMMAND))
        broker = self.hold()
        append(self.transcript, tool_result("toolu_held"))
        self.assertEqual(self.released(broker), "")

    def test_an_answer_is_still_found_after_each_program_that_looks_for_it_fails(
        self,
    ) -> None:
        programs = self.fake / "programs"
        programs.mkdir()
        looking = ("tail", "jq", "rg")
        for name in looking:
            program = programs / name
            program.write_text(
                f'#!/bin/sh\nif rm "$FAKE/{name}-fails" 2>/dev/null; then exit 2; fi\n'
                f'exec {shutil.which(name)} "$@"\n'
            )
            program.chmod(0o755)
        self.environment["PATH"] = f"{programs}:{self.environment['PATH']}"
        append(self.transcript, tool_use("toolu_held", HELD_COMMAND))
        broker = self.hold()
        for name in looking:
            (self.fake / f"{name}-fails").touch()
        append(self.transcript, tool_result("toolu_held"))
        self.assertEqual(self.released(broker), "")
        self.assertEqual(list(self.fake.glob("*-fails")), [])

    def native_hold(
        self,
        transcript: str | None = None,
        helper: str | None = None,
        patch: str | None = None,
    ) -> subprocess.Popen[str]:
        broker = self.start("--harness", "codex")
        fields = {
            "session_id": SESSION,
            "turn_id": "native-turn",
            "agent_id": helper,
            "transcript_path": transcript,
            "cwd": "/native/workspace" if patch is None else str(self.fake),
            "hook_event_name": "PermissionRequest",
            "tool_name": "Bash" if patch is None else "apply_patch",
            "tool_input": HELD_COMMAND
            if patch is None
            else {"command": patch, "file_path": "safe.txt"},
        }
        _ = cast("IO[str]", broker.stdin).write(json.dumps(fields))
        cast("IO[str]", broker.stdin).close()
        return broker

    def test_enrolled_worker_leaves_only_the_reviewed_turn_to_codex(self) -> None:
        codex = self.fake / "codex"
        codex.mkdir()
        self.environment["CODEX_HOME"] = str(codex)
        profile = codex / f"worker-{SESSION}.config.toml"
        profile.symlink_to(self.fake / "profile")
        (self.fake / "no-lead").touch()
        for turn, reviewer in (("earlier", "user"), ("native-turn", "auto_review")):
            self.turn_context("on-request", reviewer, "workspace-write", turn)
        log = self.state / "claude-permission-prompts.jsonl"
        self.assertEqual(self.released(self.native_hold(str(self.transcript))), "")
        self.assertFalse(log.exists())
        profile.unlink()
        self.assertEqual(self.released(self.native_hold(str(self.transcript))), "")
        self.assertTrue(log.is_file())
        profile.symlink_to(self.fake / "profile")
        (self.fake / "no-lead").unlink()
        self.transcript.unlink()
        for turn, reviewer in (("earlier", "auto_review"), ("native-turn", "user")):
            self.turn_context("on-request", reviewer, "workspace-write", turn)
        broker = self.native_hold(str(self.transcript))
        _ = self.held_prompt().write_text("ask\n")
        self.assertEqual(self.released(broker), "")

    def enrolled_parent(self) -> None:
        codex = self.fake / "codex"
        codex.mkdir()
        self.environment["CODEX_HOME"] = str(codex)
        (codex / f"worker-{SESSION}.config.toml").symlink_to(self.fake / "profile")
        (self.fake / "own-session").write_text("helper")

    def turn_context(
        self,
        policy: str,
        reviewer: str,
        sandbox: str,
        turn: str = "native-turn",
        *,
        cwd: str | None = None,
    ) -> None:
        append(
            self.transcript,
            {
                "type": "turn_context",
                "payload": {
                    "turn_id": turn,
                    "cwd": cwd if cwd is not None else str(self.fake),
                    "approval_policy": policy,
                    "approvals_reviewer": reviewer,
                    "sandbox_policy": {"type": sandbox},
                },
            },
        )

    def test_helper_of_enrolled_parent_defers_without_granting_permission(self) -> None:
        self.enrolled_parent()
        (self.fake / "no-lead").touch()
        self.turn_context("never", "user", "danger-full-access", "earlier")
        self.turn_context("on-request", "auto_review", "workspace-write")
        broker = self.native_hold(str(self.transcript), "helper")
        self.assertEqual(self.released(broker), "")
        self.assertFalse((self.fake / "holder-calls").exists())
        self.assertFalse((self.state / "claude-permission-prompts.jsonl").exists())

    def test_helper_missing_each_review_setting_stays_held_with_reason(self) -> None:
        self.enrolled_parent()
        for missing in ("unknown", "never", "user", "read-only"):
            with self.subTest(missing=missing):
                self.transcript.unlink(missing_ok=True)
                self.turn_context(
                    "on-request", "auto_review", "workspace-write", "earlier"
                )
                if missing != "unknown":
                    self.turn_context(
                        "never" if missing == "never" else "on-request",
                        "user" if missing == "user" else "auto_review",
                        "read-only" if missing == "read-only" else "workspace-write",
                    )
                broker = self.native_hold(str(self.transcript), "helper")
                fifo = self.held_prompt()
                held = cast(
                    "dict[str, object]",
                    parse_json(fifo.with_suffix(".json").read_text()),
                )
                _ = fifo.write_text("ask\n")
                self.assertEqual(self.released(broker), "")
                self.assertEqual(held["session_id"], "helper")
                self.assertIn(missing, str(held["review_issue"]))

    def patch_request(
        self, text: str, *, helper: bool = False
    ) -> subprocess.Popen[str]:
        return self.native_hold(
            str(self.transcript), "helper" if helper else None, text
        )

    def assert_patch_held(self, patch: str, *, helper: bool = False) -> None:
        broker = self.patch_request(patch, helper=helper)
        fifo = self.held_prompt()
        _ = fifo.write_text("ask\n")
        self.assertEqual(self.released(broker), "")

    def test_enrolled_worker_and_helper_defer_whole_project_patches(self) -> None:
        self.enrolled_parent()
        (self.fake / "no-lead").touch()
        self.turn_context("on-request", "auto_review", "workspace-write")
        (self.fake / "src").mkdir()
        (self.fake / "alias").symlink_to(self.fake / "src")
        for helper in (True, False):
            if not helper:
                (self.fake / "own-session").unlink()
            for body in (
                "*** Update File: .agents/skills/recall/scripts/hosts.py\n@@\n-old\n+new",
                "*** Add File: new file.txt\n+*** Delete File: ../not-a-header",
                f"*** Delete File: {self.fake}/src/old.txt",
                "*** Update File: src/a\n*** Move to: src/../b\n@@ f\n context\n-old\n+new\n*** End of File\n*** Add File: alias/c\n+ok",
            ):
                with self.subTest(body=body, helper=helper):
                    broker = self.patch_request(
                        f"*** Begin Patch\n{body}\n*** End Patch\n", helper=helper
                    )
                    self.assertEqual(self.released(broker), "")
                    self.assertFalse((self.fake / "holder-calls").exists())
                    self.assertFalse(
                        (self.state / "claude-permission-prompts.jsonl").exists()
                    )

    def test_any_outside_or_protected_patch_path_holds_every_edit(self) -> None:
        self.enrolled_parent()
        self.turn_context("on-request", "auto_review", "workspace-write")
        outside = self.fake.with_name("fake-other")
        outside.mkdir()
        (outside / "file").touch()
        (self.fake / "shared").hardlink_to(outside / "file")
        (self.fake / "link").symlink_to(outside)
        (self.fake / "dangling").symlink_to(outside / "missing")
        (self.fake / "loop").symlink_to(self.fake / "loop")
        (self.fake / "alias-to-config").symlink_to(self.fake / ".claude/settings.json")
        for target in (
            "../outside",
            str(outside / "file"),
            "link/new",
            "shared",
            "link/../other",
            "dangling",
            "loop/file",
            ".agents/hooks/global.json",
            "elsewhere/.claude/settings.local.json",
            "hooks/run",
            "nested/.codex/rules/default.rules",
            "misc/name.rules",
            "scripts/setup/codex-worker.config.toml",
            "scripts/setup/codex-worker-until",
            ".codex/config.toml",
            "alias-to-config",
            "nested/.claude.json",
            "config/worker-demo.config.toml",
            "lib/outward_acts.py",
            "nested/SKILL.md",
            "scripts/setup/codex-settings.json",
            "example/approvals.json",
            "AGENTS.md",
            "sub/CLAUDE.md",
            "sub/.git/config",
            "scripts/bin/claude-prompt-broker.sh",
            "scripts/codex_review.py",
        ):
            with self.subTest(target=target):
                self.assert_patch_held(
                    f"*** Begin Patch\n*** Add File: plain\n+ok\n*** Delete File: {target}\n*** End Patch"
                )
        for source, target in (
            ("plain", "../outside"),
            ("link/file", "safe"),
            ("safe", "a/SETTINGS.JSON"),
            ("rules/own", "safe"),
        ):
            with self.subTest(source=source, target=target):
                self.assert_patch_held(
                    f"*** Begin Patch\n*** Update File: {source}\n*** Move to: {target}\n@@\n-a\n+b\n*** End Patch",
                    helper=True,
                )

    def test_malformed_patches_stay_held(self) -> None:
        self.enrolled_parent()
        self.turn_context("on-request", "auto_review", "workspace-write")
        for patch in (
            "",
            "notes",
            "*** Begin Patch\n*** End Patch",
            "*** Begin Patch\n*** Add File: a\n+text",
            "*** Begin Patch\n*** Update File: a\n@@\n*** End Patch",
            "*** Begin Patch\n*** Update File: a\n*** Move to: \n@@\n-a\n+b\n*** End Patch",
            "*** Begin Patch\n*** Environment ID: remote\n*** Delete File: a\n*** End Patch",
            "*** Begin Patch\n*** Add File: a\n+text\n*** Unexpected: b\n*** End Patch",
            "*** Begin Patch\n*** Delete File: a\n*** Move to: b\n*** End Patch",
            "*** Begin Patch\n*** Delete File: \n*** End Patch",
            "*** Begin Patch\n*** Add File: a\n+ok\n*** End Patch\nignored",
            "*** Begin Patch\n*** Update File: a\n@@\n-b\n+ok\n*** Move to: b\n*** End Patch",
        ):
            with self.subTest(patch=patch):
                self.assert_patch_held(patch)

    def test_patch_requires_enrollment_and_the_helpers_exact_settings(self) -> None:
        self.enrolled_parent()
        patch = "*** Begin Patch\n*** Add File: x\n+hello\n*** End Patch"
        self.assert_patch_held(patch, helper=True)
        for policy, reviewer, sandbox in (
            ("never", "auto_review", "workspace-write"),
            ("on-request", "user", "workspace-write"),
            ("on-request", "auto_review", "danger-full-access"),
        ):
            self.turn_context(policy, reviewer, sandbox)
            self.assert_patch_held(patch, helper=True)
        self.turn_context("on-request", "auto_review", "workspace-write")
        self.turn_context(
            "on-request", "auto_review", "workspace-write", cwd="/another/project"
        )
        self.assert_patch_held(patch, helper=True)
        self.turn_context("on-request", "auto_review", "workspace-write")
        (self.fake / "codex" / f"worker-{SESSION}.config.toml").unlink()
        self.assert_patch_held(patch, helper=True)

    def tool_request(
        self, name: str, args: dict[str, object], *, helper: bool = False
    ) -> subprocess.Popen[str]:
        broker = self.start("--harness", "codex")
        fields = {
            "session_id": SESSION,
            "turn_id": "native-turn",
            "agent_id": "helper" if helper else None,
            "transcript_path": str(self.transcript),
            "cwd": str(self.fake),
            "hook_event_name": "PermissionRequest",
            "tool_name": name,
            "tool_input": args,
        }
        _ = cast("IO[str]", broker.stdin).write(json.dumps(fields))
        cast("IO[str]", broker.stdin).close()
        return broker

    def test_browse_reads_get_a_direct_broker_grant(self) -> None:
        self.enrolled_parent()
        (self.fake / "no-lead").touch()
        self.turn_context("on-request", "auto_review", "workspace-write")
        reads: list[tuple[str, dict[str, object]]] = [
            ("status", {}),
            ("tabs", {}),
            ("tabs", {"action": "list"}),
            ("tabs", {"action": "new", "url": "https://example.invalid/"}),
            ("navigate", {"url": "https://example.invalid/"}),
            ("snapshot", {"interactive": True}),
            ("scroll", {"deltaY": 400}),
            ("wait_for", {"ms": 50}),
            ("screenshot", {"tab": 3}),
            ("execute", {"code": "return await snapshot()", "tab": 42}),
            (
                "execute",
                {
                    "code": "await page.goto('https://example.invalid', {waitUntil:'load'}); return await page.content()"
                },
            ),
            (
                "execute",
                {
                    "code": "await page.waitForLoadState(); return await page.locator('main').innerText()"
                },
            ),
            (
                "execute",
                {
                    "code": "await page.goto('https://example.invalid'); return await snapshot({interactive:true});"
                },
            ),
            (
                "execute",
                {
                    "code": "await browse.navigate({url:'https://example.invalid'}); return await page.title()"
                },
            ),
            ("execute", {"code": 'return await ref("e12").innerText()'}),
            (
                "execute",
                {
                    "code": "await page.mouse.wheel(0, 120); await page.waitForTimeout(100); return await page.screenshot({fullPage:true})"
                },
            ),
            ("execute", {"code": "return await browse.tabs({action:'list'})"}),
        ]
        for helper in (True, False):
            if not helper:
                (self.fake / "own-session").unlink()
            for tool, args in reads:
                with self.subTest(tool=tool, args=args, helper=helper):
                    broker = self.tool_request(
                        f"mcp__browse__{tool}", args, helper=helper
                    )
                    self.assertEqual(parse_json(self.released(broker)), ALLOW)
                    self.assertFalse((self.fake / "holder-calls").exists())

    def assert_tool_held(self, tool: str, args: dict[str, object]) -> None:
        broker = self.tool_request(tool, args, helper=True)
        fifo = self.held_prompt()
        _ = fifo.write_text("ask\n")
        self.assertEqual(self.released(broker), "")

    def test_browse_actions_unknown_calls_and_other_servers_stay_held(self) -> None:
        self.enrolled_parent()
        self.turn_context("on-request", "auto_review", "workspace-write")
        for tool in (
            "click",
            "fill",
            "type",
            "press",
            "select",
            "hover",
            "drag",
            "eval",
            "dialog",
            "upload",
            "download",
            "submit",
            "emulate",
            "webmcp",
            "screenshot_diff",
            "network",
            "console",
            "recording",
            "handoff",
            "demonstrate",
            "settings",
            "unknown",
            "execute",
        ):
            with self.subTest(tool=tool):
                self.assert_tool_held(f"mcp__browse__{tool}", {})
        self.assert_tool_held("mcp__other__status", {})
        self.assert_tool_held("mcp__browse_extra__snapshot", {})
        self.assert_tool_held("mcp__browse__tabs", {"action": "close", "tab": 1})
        self.assert_tool_held("mcp__browse__tabs", {"action": "unknown"})
        self.assert_tool_held(
            "mcp__browse__tabs", {"action": "new", "url": "javascript:alert(1)"}
        )
        self.assert_tool_held("mcp__browse__screenshot", {"path": "local.png"})
        self.assert_tool_held("mcp__browse__snapshot", {"unknown": True})
        for code in (
            'await ref("e12").click()',
            "await snapshot(); await page.keyboard.press('Enter')",
            "await page.evaluate(() => document.title)",
            "await browse.tabs({action:'close', tab:1})",
            "await page.goto(state.next)",
            "await page.goto('https://example.invalid',{timeout:await page.close()})",
            "await browse.tabs({action:'list',action:'close'})",
            "await snapshot(); await browse.click({ref:'e12'})",
            "await page.goto('javascript:alert(1)')",
            "await page.screenshot({path:'capture.png'})",
            "await snapshot({find:await page.close()})",
            "return await page.waitForFunction('true')",
            "return await page.title() || await page.close()",
            "return await snapshot(); // comment",
            "await browse.unknown({})",
            "return await snapshot(",
            "",
        ):
            with self.subTest(code=code):
                self.assert_tool_held("mcp__browse__execute", {"code": code})

    def test_browse_requires_enrollment_and_all_three_helper_settings(self) -> None:
        self.enrolled_parent()
        for policy, reviewer, sandbox in (
            ("never", "auto_review", "workspace-write"),
            ("on-request", "user", "workspace-write"),
            ("on-request", "auto_review", "read-only"),
        ):
            self.turn_context(policy, reviewer, sandbox)
            self.assert_tool_held("mcp__browse__status", {})
        self.turn_context("on-request", "auto_review", "workspace-write")
        (self.fake / "codex" / f"worker-{SESSION}.config.toml").unlink()
        self.assert_tool_held("mcp__browse__status", {})

    def test_only_complete_literal_read_commands_get_a_direct_grant(self) -> None:
        self.enrolled_parent()
        self.turn_context("on-request", "auto_review", "workspace-write")
        (self.fake / "no-lead").touch()
        reads = (
            "rex version",
            "rex hosts",
            "rex hosts list",
            "gh issue view 123 -R tylerlaprade/agents --json title",
            "ruff check --no-fix scripts/codex_review.py",
            "git --no-optional-locks -c core.fsmonitor=false status --ignore-submodules=all",
        )
        for command in (
            *reads,
            "rex hosts remove old",
            "rex hosts; rex version",
            "rex version\ntrue",
            "rex version\n",
            "rex version > out",
            "gh issue view 123 -R another/project --json title",
            "gh issue view $(date) -R tylerlaprade/agents --json title",
            "ruff check --fix file.py",
            "ruff check --no-fix --fix",
            "git status",
            "git push",
            "agent-ledger close 123 done",
            "agent-send lead hello",
        ):
            with self.subTest(command=command):
                result = self.released(
                    self.tool_request("Bash", {"command": command}, helper=True)
                )
                if command in reads:
                    self.assertEqual(parse_json(result), ALLOW)
                else:
                    self.assertEqual(result, "")

    def test_input_control_only_for_the_verified_threads_own_live_command(self) -> None:
        self.enrolled_parent()
        self.turn_context("on-request", "auto_review", "workspace-write")
        terminal = self.tools / "codex-send"
        _ = terminal.write_text(
            '#!/bin/sh\n[ "$*" = "--owns-terminal helper exec-test 1234" ]\n'
        )
        terminal.chmod(0o755)
        base: dict[str, object] = {"parent_call_id": "exec-test", "session_id": 1234}
        (self.fake / "no-lead").touch()
        for chars in ("", "\x03", "\x04", "go\n", "\x03\n", "\x04more", "\n"):
            broker = self.tool_request(
                "write_stdin", base | {"chars": chars}, helper=True
            )
            output = self.released(broker)
            if chars in ("", "\x03", "\x04"):
                self.assertEqual(parse_json(output), ALLOW)
            else:
                self.assertEqual(output, "")
            self.assertFalse((self.fake / "holder-calls").exists())
        (self.fake / "no-lead").unlink()
        invalid: list[dict[str, object]] = [
            {"session_id": 1234, "chars": ""},
            base,
            base | {"session_id": 2, "chars": "\x03"},
            base | {"parent_call_id": "exec-elsewhere", "chars": "\x04"},
            base | {"parent_call_id": "exec-test\x1f1234\x1fallow\n", "chars": "text"},
        ]
        for args in invalid:
            self.assert_tool_held("write_stdin", args)
        self.turn_context("on-request", "user", "workspace-write")
        self.assert_tool_held("write_stdin", base | {"chars": ""})

    def test_codex_native_approval_keeps_source_and_works_without_a_claude_transcript(
        self,
    ) -> None:
        broker = self.native_hold()
        fifo = self.held_prompt()
        held = cast(
            "dict[str, object]", parse_json(fifo.with_suffix(".json").read_text())
        )
        self.assertEqual(held["harness"], "codex")
        self.assertEqual(held["turn_id"], "native-turn")
        self.assertEqual(held["session_id"], SESSION)
        self.assertEqual(held["hook_scope_session_id"], SESSION)
        self.assertEqual(held["tool_name"], "Bash")
        self.assertEqual(held["cwd"], "/native/workspace")
        _ = fifo.write_text("allow\n")
        self.assertEqual(parse_json(self.released(broker)), ALLOW)

    def test_codex_parent_scope_is_canonicalized_before_native_holder_routing(
        self,
    ) -> None:
        (self.fake / "own-session").write_text("actual-child")
        broker = self.native_hold()
        fifo = self.held_prompt()
        held = cast(
            "dict[str,object]", parse_json(fifo.with_suffix(".json").read_text())
        )
        self.assertEqual(held["session_id"], "actual-child")
        self.assertEqual(held["hook_scope_session_id"], SESSION)
        self.assertEqual(
            (self.fake / "holder-calls").read_text(),
            "holder actual-child /native/workspace --harness codex\n",
        )
        _ = fifo.write_text("deny Controlled child denial\n")
        self.assertIn("Controlled child denial", self.released(broker))

    def test_unverified_codex_subject_does_not_create_a_hold_or_grant_a_decision(
        self,
    ) -> None:
        (self.fake / "mapping-unavailable").touch()
        broker = self.native_hold()
        output, _ = broker.communicate(timeout=DEADLINE_SECONDS)
        self.assertEqual(broker.returncode, 0)
        self.assertEqual(output, "")
        self.assertEqual(self.holding(), [])
        self.assertFalse((self.fake / "holder-calls").exists())

    def test_a_pause_while_the_codex_subject_is_read_still_makes_a_hold(self) -> None:
        leads = self.tools / "leads"
        shebang, program = leads.read_text().split("\n", 1)
        leads.write_text(f"{shebang}\n{PAUSED_ONCE}{program}")
        broker = self.native_hold()
        _ = self.held_prompt().write_text("allow\n")
        self.assertIn("allow", self.released(broker))

    def test_codex_native_denial_returns_message_and_releases_the_hold(self) -> None:
        broker = self.native_hold()
        _ = self.held_prompt().write_text("deny Controlled native denial.\n")
        output = cast("dict[str,object]", parse_json(self.released(broker)))
        self.assertIn("Controlled native denial.", str(output))
        self.assertIn("deny", str(output))

    def test_codex_native_cancel_removes_the_hold_without_a_decision(self) -> None:
        broker = self.native_hold()
        _ = self.held_prompt()
        broker.terminate()
        self.assertEqual(self.released(broker), "")

    def test_a_legacy_reader_does_not_advertise_framed_answers(self) -> None:
        broker = self.native_hold()
        held = cast(
            "dict[str, object]",
            parse_json(self.held_prompt().with_suffix(".json").read_text()),
        )
        self.assertNotIn("brokerProtocol", held)
        broker.terminate()
        self.assertEqual(self.released(broker), "")

    def test_framed_answers_use_the_installed_reader_before_native_decision(
        self,
    ) -> None:
        library = self.tools.parents[1] / "lib"
        library.mkdir()
        (library / "prompt_responses.py").touch()
        consumer = self.tools / "answer-prompt"
        consumer.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE/frame"\n[ "$1" != --ready ] || exit 0\nprintf "%s\\n" "deny Exact native frame answer"\n'
        )
        consumer.chmod(0o755)
        broker = self.native_hold()
        fifo = self.held_prompt()
        held = cast(
            "dict[str, object]", parse_json(fifo.with_suffix(".json").read_text())
        )
        self.assertEqual(held["brokerProtocol"], "bossman-fifo/2")
        frame = '{"protocol":"bossman-fifo/2","key":"one-answer","scope":"exact"}'
        _ = fifo.write_text(frame + "\n")
        output = cast("dict[str, object]", parse_json(self.released(broker)))
        self.assertIn("Exact native frame answer", str(output))
        self.assertEqual(
            (self.fake / "frame").read_text(),
            f"--recover {fifo.stem} {frame}\n--ready {fifo.stem} {frame}\n",
        )

    def test_interrupted_answer_helper_recovers_without_another_fifo_write(
        self,
    ) -> None:
        library = self.tools.parents[1] / "lib"
        library.mkdir()
        (library / "prompt_responses.py").touch()
        consumer = self.tools / "answer-prompt"
        consumer.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE/frame"\n[ "$1" != --ready ] || exit 0\nif [ ! -f "$FAKE/interrupted" ]; then touch "$FAKE/interrupted"; exit 75; fi\nprintf "%s\\n" "deny Recovered committed native answer"\n'
        )
        consumer.chmod(0o755)
        broker = self.native_hold()
        fifo = self.held_prompt()
        frame = '{"protocol":"bossman-fifo/2","key":"recover-one","scope":"exact"}'
        _ = fifo.write_text(frame + "\n")
        output = cast("dict[str, object]", parse_json(self.released(broker)))
        self.assertIn("Recovered committed native answer", str(output))
        self.assertEqual(
            (self.fake / "frame").read_text(),
            f"--recover {fifo.stem} {frame}\n--recover {fifo.stem} {frame}\n--ready {fifo.stem} {frame}\n",
        )

    def test_codex_live_broker_does_not_use_the_default_ten_minute_hook_timeout(
        self,
    ) -> None:
        config = cast(
            "dict[str,object]",
            parse_json((REPOSITORY / ".codex/hooks/global.json").read_text()),
        )
        hooks = cast("dict[str,object]", config["hooks"])
        groups = cast("list[dict[str,object]]", hooks["PermissionRequest"])
        brokers = [
            handler
            for group in groups
            for handler in cast("list[dict[str,object]]", group["hooks"])
            if str(handler.get("command")).endswith("--harness codex")
        ]
        self.assertEqual(len(brokers), 1)
        self.assertEqual(brokers[0].get("timeout"), 604800)

    def test_a_tool_call_recorded_after_the_hold_began_is_found(self) -> None:
        append(self.transcript, {"type": "system", "subtype": "turn_duration"})
        broker = self.hold()
        append(
            self.transcript,
            tool_use("toolu_held", HELD_COMMAND),
            tool_result("toolu_held"),
        )
        self.assertEqual(self.released(broker), "")

    def test_a_subagents_dialog_is_read_from_its_own_transcript(self) -> None:
        agent = self.transcript.with_suffix("") / "subagents" / "agent-a1b2.jsonl"
        append(agent, tool_use("toolu_held", HELD_COMMAND))
        broker = self.hold("a1b2")
        append(self.transcript, tool_result("toolu_held"))
        self.stays_held(broker)
        append(agent, tool_result("toolu_held"))
        self.assertEqual(self.released(broker), "")

    def test_other_results_leave_the_hold_for_the_lead(self) -> None:
        append(
            self.transcript,
            tool_use("toolu_earlier", HELD_COMMAND),
            tool_result("toolu_earlier"),
            tool_use("toolu_held", HELD_COMMAND),
        )
        broker = self.hold()
        append(
            self.transcript,
            tool_use("toolu_other", OTHER_COMMAND),
            tool_result("toolu_other"),
        )
        self.stays_held(broker)
        _ = self.held_prompt().write_text("allow\n")
        self.assertEqual(parse_json(self.released(broker)), ALLOW)

    def block_the_lead(self) -> None:
        sessions = Path(self.environment["HOME"]) / ".claude" / "sessions"
        sessions.mkdir(parents=True)
        record = {"pid": os.getpid(), "name": "Bossman", "status": "waiting"}
        _ = (sessions / f"{os.getpid()}.json").write_text(
            json.dumps(record, separators=(",", ":"))
        )

    def test_a_lead_blocked_on_its_own_dialog_hands_the_hold_to_its_cover(
        self,
    ) -> None:
        cover = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(cover.wait)
        self.addCleanup(cover.kill)
        _ = self.hold()
        held = self.held_prompt().with_suffix(".json")
        _ = (self.fake / "holder").write_text(f"{cover.pid} Bossman Pro\n")
        self.block_the_lead()
        deadline = time.monotonic() + DEADLINE_SECONDS
        while (request := cast("dict[str, object]", parse_json(held.read_text()))).get(
            "holder"
        ) != "Bossman Pro":
            self.assertLess(time.monotonic(), deadline, "the hold never moved")
            time.sleep(0.05)
        self.assertEqual(request.get("holder_pid"), cover.pid)

    def test_a_prompt_is_held_before_it_is_logged(self) -> None:
        log = self.state / "claude-permission-prompts.jsonl"
        os.mkfifo(log)
        cover = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(cover.wait)
        self.addCleanup(cover.kill)
        _ = self.hold()
        held = self.held_prompt().with_suffix(".json")
        self.assertEqual(log.read_text(), held.read_text())
        _ = (self.fake / "holder").write_text(f"{cover.pid} Bossman Pro\n")
        self.block_the_lead()
        self.assertEqual(log.read_text(), held.read_text())
        self.assertIn('"holder":"Bossman Pro"', held.read_text())

    def test_a_hold_file_is_never_read_half_written(self) -> None:
        ready, release = self.fake / "rewrite-ready", self.fake / "rewrite-release"
        os.mkfifo(ready)
        os.mkfifo(release)
        tee = self.fake / "tee"
        tee.write_text(
            """#!/opt/homebrew/bin/python3
import json, os, select, sys
from pathlib import Path
root = Path(os.environ['FAKE'])
marker = root / 'partial-rewrite'
if not marker.exists():
    os.execv('/usr/bin/tee', ['tee', *sys.argv[1:]])
marker.unlink()
data = sys.stdin.buffer.read()
with Path(sys.argv[1]).open('wb') as output:
    output.write(data[:len(data)//2])
    output.flush()
    resume = os.open(root / 'rewrite-release', os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(os.open(root / 'rewrite-ready', os.O_WRONLY | os.O_NONBLOCK), 'w') as signal:
        signal.write(json.dumps({'path': sys.argv[1]}) + '\\n')
    try:
        readable, _, _ = select.select([resume], [], [], 60)
        if not readable:
            raise SystemExit('test staging release was not supplied')
        os.read(resume, 1)
    finally:
        os.close(resume)
    output.write(data[len(data)//2:])
sys.stdout.buffer.write(data)
"""
        )
        tee.chmod(0o755)
        self.environment["PATH"] = (
            str(self.fake) + os.pathsep + self.environment["PATH"]
        )
        _ = self.hold()
        held = self.held_prompt().with_suffix(".json")
        original, inode = held.read_bytes(), held.stat().st_ino
        (self.fake / "holder").write_text(f"{os.getpid()} Bossman Pro\n")
        ready_fd = os.open(ready, os.O_RDWR | os.O_NONBLOCK)
        release_fd = os.open(release, os.O_RDWR)
        try:
            (self.fake / "partial-rewrite").touch()
            self.block_the_lead()
            readable, _, _ = select.select(
                [ready_fd], list[int](), list[int](), DEADLINE_SECONDS
            )
            self.assertEqual(
                readable, [ready_fd], "the controlled staging write did not begin"
            )
            staged = Path(
                cast("dict[str,str]", parse_json(os.read(ready_fd, 4096).decode()))[
                    "path"
                ]
            )
            self.assertEqual(held.read_bytes(), original)
            _ = parse_json(held.read_text())
            with self.assertRaises(json.JSONDecodeError):
                _ = parse_json(staged.read_text())
        finally:
            _ = os.write(release_fd, b"x")
            os.close(release_fd)
            os.close(ready_fd)
            (
                Path(self.environment["HOME"])
                / ".claude/sessions"
                / f"{os.getpid()}.json"
            ).unlink(missing_ok=True)
        deadline = time.monotonic() + DEADLINE_SECONDS
        while held.stat().st_ino == inode:
            self.assertLess(
                time.monotonic(), deadline, "the staged hold was not published"
            )
            time.sleep(0.01)
        self.assertEqual(
            cast("dict[str,object]", parse_json(held.read_text()))["holder"],
            "Bossman Pro",
        )

    def test_a_blocked_lead_with_no_cover_leaves_the_normal_dialog(self) -> None:
        broker = self.hold()
        (self.fake / "no-lead").touch()
        self.block_the_lead()
        self.assertEqual(self.released(broker), "")

    def test_the_hold_ends_when_claude_code_is_gone(self) -> None:
        request = self.state / "request.json"
        _ = request.write_text(self.request())
        claude = subprocess.Popen(
            ["/bin/sh", "-c", '"$0" < "$1" > /dev/null & wait', self.broker, request],
            env=self.environment,
            pass_fds=(self.running,),
        )
        broker = int(self.held_prompt().stem.rpartition("-")[2])
        self.addCleanup(kill_if_alive, broker)
        claude.kill()
        _ = claude.wait()
        deadline = time.monotonic() + DEADLINE_SECONDS
        while alive(broker) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(broker))
        self.assertEqual(list(self.held.iterdir()), [])

    def ask(self) -> subprocess.Popen[str]:
        broker = self.start()
        _ = cast("IO[str]", broker.stdin).write(self.request(question=True))
        cast("IO[str]", broker.stdin).close()
        deadline = time.monotonic() + DEADLINE_SECONDS
        while not (self.fake / "opened.json").exists():
            self.assertLess(time.monotonic(), deadline, "the dialog was never recorded")
            time.sleep(0.05)
        return broker

    def prompt_id(self) -> str:
        opened = cast(
            "dict[str, str]", parse_json((self.fake / "opened.json").read_text())
        )
        return opened["prompt_id"]

    def walk_away(self) -> None:
        dialogs = self.state / "claude-dialogs"
        dialogs.mkdir(exist_ok=True)
        (dialogs / f"{self.prompt_id()}.walked").touch()

    def calls(self) -> list[str]:
        return (self.fake / "calls").read_text().splitlines()

    def test_a_question_with_no_lead_stays_recorded_until_answered_by_hand(
        self,
    ) -> None:
        (self.fake / "no-lead").touch()
        append(self.transcript, tool_use("toolu_asked", QUESTION, "AskUserQuestion"))
        broker = self.ask()
        self.stays_held(broker)
        append(self.transcript, tool_result("toolu_asked"))
        self.assertEqual(self.released(broker), "")

    def test_a_question_walked_away_from_ends_with_the_cards_deny(self) -> None:
        (self.fake / "no-lead").touch()
        _ = (self.fake / "convert").write_text(CARD_MESSAGE)
        broker = self.ask()
        self.walk_away()
        decision = {"behavior": "deny", "message": CARD_MESSAGE}
        expected = {
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": decision,
            }
        }
        self.assertEqual(parse_json(self.released(broker)), expected)
        self.assertIn(f"convert {self.prompt_id()}", self.calls())

    def test_a_leads_carded_ends_the_question_with_the_cards_deny(self) -> None:
        broker = self.ask()
        _ = self.held_prompt().write_text("carded\n")
        output = cast(
            "dict[str, dict[str, dict[str, str]]]", parse_json(self.released(broker))
        )
        decision = output["hookSpecificOutput"]["decision"]
        self.assertEqual(decision["behavior"], "deny")
        self.assertIn("phone queue as a card", decision["message"])

    def test_a_walk_away_with_no_lead_to_write_the_card_leaves_the_dialog(self) -> None:
        (self.fake / "no-lead").touch()
        broker = self.ask()
        self.walk_away()
        self.stays_held(broker)

    def test_pending_walk_away_calls_convert_once_while_marker_stays(self) -> None:
        (self.fake / "no-lead").touch()
        broker = self.ask()
        prompt = self.prompt_id()
        record = self.state / "claude-dialogs" / f"{prompt}.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        convert_script = (
            "#!/bin/sh\n"
            'echo "$*" >> "$FAKE/calls"\n'
            'if [ "$1" = "open" ]; then\n'
            '  cat > "$FAKE/opening.json" && mv "$FAKE/opening.json" "$FAKE/opened.json"\n'
            'elif [ "$1" = "convert" ]; then\n'
            f'  printf \'{{"queueCapture": {{"state": "pending", "writer": "Bossman"}}}}\' > "{record}"\n'
            "fi\n"
        )
        _ = (self.tools / "dialogs").write_text(convert_script)
        (self.tools / "dialogs").chmod(0o755)
        self.walk_away()
        deadline = time.monotonic() + DEADLINE_SECONDS
        while not any(call == f"convert {prompt}" for call in self.calls()):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        before = len((self.fake / "polls").read_bytes())
        deadline = time.monotonic() + DEADLINE_SECONDS
        while len((self.fake / "polls").read_bytes()) < before + 5:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        converts = [call for call in self.calls() if call == f"convert {prompt}"]
        self.assertEqual(converts, [f"convert {prompt}"])
        self.assertTrue((self.state / "claude-dialogs" / f"{prompt}.walked").exists())
        append(self.transcript, tool_use("toolu_done", QUESTION, "AskUserQuestion"))
        self.assertIsNone(broker.poll())
        broker.terminate()
        _ = broker.wait(timeout=DEADLINE_SECONDS)

    def test_a_leads_ask_on_a_question_ends_only_the_hold(self) -> None:
        _ = (self.fake / "convert").write_text(CARD_MESSAGE)
        broker = self.ask()
        _ = self.held_prompt().write_text("ask\n")
        self.stays_held(broker)
        self.assertEqual(self.holding(), [])
        self.walk_away()
        decision = cast(
            "dict[str, dict[str, dict[str, str]]]", parse_json(self.released(broker))
        )
        self.assertEqual(
            decision["hookSpecificOutput"]["decision"]["message"], CARD_MESSAGE
        )

    def closing_calls(self) -> list[str]:
        deadline = time.monotonic() + DEADLINE_SECONDS
        while not any(call.startswith("close") for call in self.calls()):
            self.assertLess(time.monotonic(), deadline, "the dialog was never closed")
            time.sleep(0.05)
        return self.calls()


if __name__ == "__main__":
    unittest.main()
