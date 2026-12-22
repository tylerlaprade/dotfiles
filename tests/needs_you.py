# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs needs-you.sh against a fake Rex whose tabs run their command right away and keep what it printed."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
NEEDS_YOU = REPOSITORY / "scripts/bin/needs-you.sh"
REX_PATH = REPOSITORY / "scripts/bin/rex-path.sh"
APP: dict[str, object] = {
    "client_id": "client:app",
    "info": {"kind": "app"},
    "connection_state": "connected",
}
TITLE_REPORTER: dict[str, object] = {
    "client_id": "client:title",
    "info": {"kind": "other"},
    "connection_state": "connected",
}
NEEDS_YOU_SESSION = {"session_id": "session:needs", "label": "Needs you"}
WORKERS = {"session_id": "session:workers", "label": "Workers"}
PLACE = re.compile(r"\b(?:here|tab|nowhere)\b")
BOSSES = {"session_id": "session:bosses", "label": "Bosses"}
NAMED = {"session_id": "session:named", "label": "Named"}
REVIEW = {"session_id": "session:review", "label": "Review"}
FAKE_REX = """#!/bin/bash
printf '%s\\n' "$*" >> "$STATE/calls"
[[ $1 == --autostart=false ]] && shift
case "$1 ${2:-}" in
  "client ls") [[ -f $STATE/clients ]] || exit 1; cat "$STATE/clients" ;;
  "ls --json")
    if [[ -f $STATE/unlisted && -f $STATE/status ]]; then echo "timed out" >&2; exit 1; fi
    cat "$STATE/sessions"
    ;;
  "whoami --json") cat "$STATE/whoami" ;;
  "new "*|"window new")
    verb=$1
    while [[ $1 != -- ]]; do shift; done
    shift
    "$@" > "$STATE/screen" 2>&1
    echo $? > "$STATE/status"
    if [[ $verb == new ]]; then
      echo '{"session_id":"session:made","initial_windows":[{"window_id":"window:step","block_ids":["block:step"]}]}'
    else
      echo '{"window_id":"window:step","block_ids":["block:step"]}'
    fi
    ;;
  "wait block:step")
    if [[ -f $STATE/closed ]]; then echo '{"block_id":"block:step"}'; exit 1; fi
    code=$(cat "$STATE/status")
    printf '{"exit_code":%s}\\n' "$code"
    exit "$code"
    ;;
  "capture -b") cat "$STATE/screen" ;;
  "window close") ;;
  "session move") ;;
  "session inspect") cat "$STATE/windows" ;;
  "kill "*) ;;
  *) echo "fake rex: no answer for $*" >&2; exit 9 ;;
esac
"""


@final
class NeedsYouTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.state = root / "state"
        self.state.mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        self.folder = root / "work"
        self.folder.mkdir()
        rex = self.bin / "rex"
        rex.write_text(FAKE_REX)
        rex.chmod(0o755)
        self.script: Path = NEEDS_YOU
        self.connect(APP)
        self.list_sessions(NEEDS_YOU_SESSION)
        self.tabs_left()

    def tabs_left(self, *windows: str) -> None:
        listed = [{"window_id": window} for window in windows]
        (self.state / "windows").write_text(json.dumps({"windows": listed}))

    def connect(self, *clients: dict[str, object]) -> None:
        (self.state / "clients").write_text(json.dumps({"clients": list(clients)}))

    def list_sessions(self, *sessions: dict[str, str]) -> None:
        (self.state / "sessions").write_text(json.dumps({"sessions": list(sessions)}))

    def needs_you(
        self, *arguments: str, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(self.script), *arguments],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            cwd=self.folder,
            env={
                "HOME": os.environ["HOME"],
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "STATE": str(self.state),
                "REX_BLOCK": "block:caller",
                **environment,
            },
        )

    def where(self, **environment: str) -> str:
        return self.needs_you("--where", **environment).stdout.strip()

    def calls(self) -> list[str]:
        return (self.state / "calls").read_text().splitlines()

    def test_with_no_terminal_a_step_goes_to_a_tab_only_while_a_rex_app_is_connected(
        self,
    ) -> None:
        self.assertEqual(self.where(), "tab")
        self.connect(TITLE_REPORTER)
        self.assertEqual(self.where(), "nowhere")
        (self.state / "clients").unlink()
        self.assertEqual(self.where(), "nowhere")

    def test_a_step_still_reports_when_rex_can_t_list_sessions_after_its_tab_opens(
        self,
    ) -> None:
        (self.state / "unlisted").touch()
        result = self.needs_you("Say hello", "/bin/echo", "hello")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.endswith("hello\n"), result.stdout)
        self.assertIn("window close window:step", self.calls())

    def test_inside_a_needs_you_tab_a_step_runs_right_there(self) -> None:
        self.assertEqual(self.where(NEEDS_YOU_STEP="1"), "here")

    def where_in_a_terminal(self, **environment: str) -> str:
        typed = subprocess.run(
            [
                "/usr/bin/script",
                "-q",
                "/dev/null",
                "/bin/bash",
                str(NEEDS_YOU),
                "--where",
            ],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={
                "HOME": os.environ["HOME"],
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "STATE": str(self.state),
                **environment,
            },
        )
        places = [match[0] for match in PLACE.finditer(typed.stdout)]
        return places[-1]

    def rex_tab_in(self, session: dict[str, str], window: str | None) -> None:
        self.list_sessions(BOSSES, WORKERS, NAMED, NEEDS_YOU_SESSION)
        whoami = {
            "session_id": session["session_id"],
            "window_id": window,
            "block_id": "block:caller",
        }
        (self.state / "whoami").write_text(json.dumps(whoami))

    def test_a_terminal_outside_rex_answers_right_there(self) -> None:
        self.assertEqual(self.where_in_a_terminal(), "here")

    def test_a_rex_tab_tyler_has_open_outside_workers_answers_right_there(self) -> None:
        self.rex_tab_in(BOSSES, "window:his")
        self.assertEqual(self.where_in_a_terminal(REX_BLOCK="block:caller"), "here")

    def test_a_rex_tab_in_workers_named_or_no_tab_sends_the_step_to_needs_you(
        self,
    ) -> None:
        self.rex_tab_in(WORKERS, "window:worker")
        self.assertEqual(self.where_in_a_terminal(REX_BLOCK="block:caller"), "tab")
        self.rex_tab_in(NAMED, "window:named")
        self.assertEqual(self.where_in_a_terminal(REX_BLOCK="block:caller"), "tab")
        self.rex_tab_in(BOSSES, None)
        self.assertEqual(self.where_in_a_terminal(REX_BLOCK="block:caller"), "tab")

    def test_a_step_runs_in_its_own_tab_marked_blocked_and_returns_its_status(
        self,
    ) -> None:
        result = self.needs_you(
            "Approve sudo: Host name", "/bin/sh", "-c", 'echo "in $PWD"; exit 5'
        )
        self.assertEqual(result.returncode, 5)
        message = base64.b64encode(b"Approve sudo: Host name").decode()
        self.assertIn(
            f"\033]7501;state=blocked:app=needs-you:msg={message}\007", result.stdout
        )
        self.assertIn(f"in {self.folder.resolve()}", result.stdout)
        opened = next(call for call in self.calls() if call.startswith("window new"))
        self.assertTrue(
            opened.startswith(
                f"window new -s session:needs Approve sudo: Host name --focus=false -c {self.folder.resolve()} --shell=none --keep-open --json -- /usr/bin/env PATH={self.bin}:/usr/bin:/bin NEEDS_YOU_STEP=1"
            ),
            opened,
        )
        self.assertIn("window close window:step", self.calls())
        self.assertIn("kill session:needs", self.calls())

    def test_a_long_step_gets_a_shortened_tab_label_and_its_full_text_in_the_tab(
        self,
    ) -> None:
        what = "Files & Folders: " + "turn on Brave Browser and Google Chrome " * 4
        result = self.needs_you(what, "/bin/sh", "-c", "exit 0")
        self.assertEqual(result.returncode, 0, result.stderr)
        opened = next(call for call in self.calls() if call.startswith("window new"))
        label = opened.removeprefix("window new -s session:needs ").split(
            " --focus=false", 1
        )[0]
        self.assertEqual(label, what[:127] + "…")
        self.assertIn(f" {what}", opened.split("NEEDS_YOU_STEP=1", 1)[1])

    def test_a_tab_tyler_opened_in_needs_you_keeps_the_session(self) -> None:
        self.tabs_left("window:his")
        result = self.needs_you(
            "Approve sudo: Xcode license", "/bin/sh", "-c", "exit 0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("window close window:step", self.calls())
        self.assertNotIn("kill session:needs", self.calls())

    def test_a_missing_needs_you_session_is_made_with_the_step_as_its_tab(self) -> None:
        self.list_sessions(WORKERS)
        result = self.needs_you(
            "Sign in to GitHub in the browser", "/bin/sh", "-c", "exit 0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            any(
                call.startswith(
                    "new Needs you --window Sign in to GitHub in the browser"
                )
                for call in self.calls()
            )
        )
        self.assertIn("window close window:step", self.calls())
        self.assertIn("kill session:made", self.calls())

    def test_the_needs_you_session_goes_first_with_review_right_after_it(self) -> None:
        self.list_sessions(WORKERS, REVIEW, NEEDS_YOU_SESSION)
        result = self.needs_you("Approve sudo: Host name", "/bin/sh", "-c", "exit 0")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertEqual(
            [call for call in calls if call.startswith("session move")],
            [
                "session move session:needs --index 1",
                "session move session:review --after session:needs",
            ],
        )
        self.assertLess(
            calls.index("session move session:needs --index 1"),
            calls.index("wait block:step --json"),
        )

    def test_a_made_needs_you_session_goes_first_and_leaves_review_alone_when_there_is_none(
        self,
    ) -> None:
        self.list_sessions(WORKERS)
        result = self.needs_you(
            "Sign in to GitHub in the browser", "/bin/sh", "-c", "exit 0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [call for call in self.calls() if call.startswith("session move")],
            ["session move session:made --index 1"],
        )

    def test_a_tab_tyler_closes_leaves_the_step_for_later(self) -> None:
        (self.state / "closed").touch()
        result = self.needs_you("Approve sudo: Host name", "/bin/sh", "-c", "exit 0")
        self.assertEqual(result.returncode, 75)
        self.assertIn(
            'Tyler closed the tab for "Approve sudo: Host name"', result.stderr
        )
        self.assertIn("kill session:needs", self.calls())

    def test_a_stop_on_an_unset_variable_fails_under_macos_bash_and_still_closes_the_tab(
        self,
    ) -> None:
        copy = self.folder.parent / "copy"
        copy.mkdir()
        shutil.copy2(REX_PATH, copy / REX_PATH.name)
        trapped = "trap close_tab EXIT\n"
        text = NEEDS_YOU.read_text()
        self.assertEqual(text.count(trapped), 1)
        self.script = copy / NEEDS_YOU.name
        self.script.write_text(
            text.replace(trapped, trapped + ': "$an_unset_variable"\n')
        )
        self.script.chmod(0o755)
        result = self.needs_you("Approve sudo: Host name", "/bin/sh", "-c", "exit 0")
        self.assertIn("an_unset_variable: unbound variable", result.stderr)
        self.assertEqual(result.returncode, 1)
        self.assertIn("window close window:step", self.calls())

    def test_with_nowhere_to_show_it_the_step_does_not_run(self) -> None:
        self.connect()
        ran = self.state / "ran"
        result = self.needs_you(
            "Turn on Accessibility for python3", "/usr/bin/touch", str(ran)
        )
        self.assertEqual(result.returncode, 75)
        self.assertIn(
            'nothing here can show Tyler "Turn on Accessibility for python3"',
            result.stderr,
        )
        self.assertFalse(ran.exists())


if __name__ == "__main__":
    unittest.main()
