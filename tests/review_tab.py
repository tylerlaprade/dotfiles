# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs review-tab.sh against a fake Rex that records its calls and answers from files."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
REVIEW_TAB = REPOSITORY / "scripts/bin/review-tab.sh"
NEEDS_YOU = {"session_id": "session:needs", "label": "Needs you"}
REVIEW = {"session_id": "session:review", "label": "Review"}
WORKERS = {"session_id": "session:workers", "label": "Workers"}
FAKE_REX = """#!/bin/bash
printf '%s\\n' "$*" >> "$STATE/calls"
[[ $1 == -S ]] && shift 2
[[ "$1 ${2:-}" != "$(cat "$STATE/down" 2>/dev/null)" ]] || { echo "connection refused" >&2; exit 4; }
case "$1 ${2:-}" in
  "ls --json") cat "$STATE/sessions" ;;
  "new Review") echo '{"session_id":"session:made","initial_windows":[{"window_id":"window:empty"}]}' ;;
  "window move") [[ "$*" != *window:gone* ]] || { echo "no window window:gone" >&2; exit 1; } ;;
  "window inspect") cat "$STATE/window" ;;
  "session inspect") cat "$STATE/inspected" ;;
  "window close"|"session move"|"kill session:made") ;;
  *) echo "fake rex: no answer for $*" >&2; exit 9 ;;
esac
"""


def tab(label: str, *panes: str) -> dict[str, object]:
    return {"label": label, "layers": [{"blocks": [{"label": pane} for pane in panes]}]}


BARE_TABS = ("Website: four designs", "Bossman tab titles", "Nulspace swarm")


@final
class ReviewTabTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.state = root / "state"
        self.state.mkdir()
        self.show(tab("Glow", "shell", "Decide"))
        self.bin = root / "bin"
        self.bin.mkdir()
        rex = self.bin / "rex"
        rex.write_text(FAKE_REX)
        rex.chmod(0o755)
        rex_path = self.bin / "rex-path"
        rex_path.write_text(f"#!/bin/bash\necho {rex}\n")
        rex_path.chmod(0o755)

    def show(self, window: dict[str, object]) -> None:
        (self.state / "window").write_text(json.dumps(window))

    def review_tab(
        self, sessions: list[dict[str, str]], *arguments: str, status: int = 0
    ) -> list[str]:
        self.run_review_tab(sessions, *arguments, status=status)
        return (self.state / "calls").read_text().splitlines()

    def run_review_tab(
        self, sessions: list[dict[str, str]], *arguments: str, status: int
    ) -> subprocess.CompletedProcess[str]:
        (self.state / "sessions").write_text(json.dumps({"sessions": sessions}))
        result = subprocess.run(
            ["/bin/bash", str(REVIEW_TAB), *arguments],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={
                "HOME": os.environ["HOME"],
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "STATE": str(self.state),
            },
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def test_a_tab_with_nowhere_to_answer_stays_out_of_review(self) -> None:
        for label in BARE_TABS:
            with self.subTest(label):
                self.show(tab(label, "shell"))
                (self.state / "calls").unlink(missing_ok=True)
                result = self.run_review_tab([WORKERS], "window:tab", status=1)
                self.assertIn(f'"{label}" has no Decide pane', result.stderr)
                self.assertEqual(
                    (self.state / "calls").read_text().splitlines(),
                    ["ls --json", "window inspect window:tab --json"],
                )

    def test_a_check_counts_only_a_review_tab_with_a_place_to_answer(self) -> None:
        tabs = [tab(label, "shell") for label in BARE_TABS]
        tabs.append(tab("Glow", "shell", "Decide"))
        (self.state / "inspected").write_text(json.dumps({"windows": tabs}))
        for label, status, says in (
            *((label, 1, "with no Decide pane") for label in BARE_TABS),
            ("Canvas email", 1, 'no tab named "Canvas email"'),
            ("Glow", 0, 'delivered: "Glow"'),
        ):
            with self.subTest(label):
                found = self.run_review_tab([REVIEW], "--check", label, status=status)
                self.assertIn(says, found.stdout)

    def test_a_check_that_cannot_read_rex_gives_no_verdict(self) -> None:
        for call in ("ls --json", "session inspect"):
            with self.subTest(call):
                (self.state / "down").write_text(call)
                found = self.run_review_tab([REVIEW], "--check", "Glow", status=4)
                self.assertEqual(found.stdout, "")
                self.assertIn("connection refused", found.stderr)

    def test_a_check_that_reads_something_other_than_tabs_gives_no_verdict(
        self,
    ) -> None:
        (self.state / "inspected").write_text("not JSON")
        found = self.run_review_tab([REVIEW], "--check", "Glow", status=2)
        self.assertEqual(found.stdout, "")

    def test_nothing_is_delivered_in_a_review_session_kept_with_no_tabs(self) -> None:
        (self.state / "inspected").write_text('{"windows": null}')
        found = self.run_review_tab([REVIEW], "--check", "Glow", status=1)
        self.assertIn('no tab named "Glow" is in Review', found.stdout)

    def test_a_check_refuses_words_after_the_label(self) -> None:
        found = self.run_review_tab(
            [REVIEW], "--check", "Glow", "-S", "studio", status=2
        )
        self.assertIn("Usage:", found.stderr)

    def test_nothing_is_delivered_where_there_is_no_review_session(self) -> None:
        found = self.run_review_tab(
            [WORKERS], "-S", "studio", "--check", "Glow", status=1
        )
        self.assertIn('no tab named "Glow" is in Review on studio', found.stdout)

    def test_a_tab_moves_into_the_existing_review_session_where_tyler_put_it(
        self,
    ) -> None:
        calls = self.review_tab([WORKERS, NEEDS_YOU, REVIEW], "window:tab")
        self.assertEqual(
            calls[1:],
            [
                "window inspect window:tab --json",
                "window move window:tab --to session:review",
            ],
        )

    def test_a_made_review_goes_first_when_there_is_no_needs_you_session(self) -> None:
        calls = self.review_tab([WORKERS], "window:tab")
        self.assertEqual(calls[-1], "session move session:made --index 1")

    def test_a_missing_review_session_is_made_and_its_empty_first_window_closed(
        self,
    ) -> None:
        calls = self.review_tab([WORKERS, NEEDS_YOU], "window:tab")
        self.assertEqual(
            calls[1:],
            [
                "window inspect window:tab --json",
                "new Review --json",
                "window move window:tab --to session:made",
                "window close window:empty",
                "session move session:made --after session:needs",
            ],
        )

    def test_a_tab_that_can_t_move_leaves_no_empty_review_session(self) -> None:
        (self.state / "inspected").write_text('{"windows": []}')
        calls = self.review_tab([WORKERS, NEEDS_YOU], "window:gone", status=1)
        self.assertEqual(
            calls[4:],
            [
                "window close window:empty",
                "session inspect session:made --json",
                "kill session:made",
            ],
        )

    def test_a_review_session_another_tab_joined_meanwhile_stays(self) -> None:
        (self.state / "inspected").write_text('{"windows": [{"window_id": "w"}]}')
        calls = self.review_tab([WORKERS], "window:gone", status=1)
        self.assertNotIn("kill session:made", calls)

    def test_without_a_window_rex_uses_the_caller_s_own(self) -> None:
        calls = self.review_tab([WORKERS, REVIEW])
        self.assertEqual(
            calls[1:], ["window inspect --json", "window move --to session:review"]
        )

    def test_a_host_goes_to_every_rex_call(self) -> None:
        calls = self.review_tab([WORKERS, REVIEW], "-S", "studio", "window:tab")
        self.assertTrue(all(call.startswith("-S studio ") for call in calls), calls)


if __name__ == "__main__":
    unittest.main()
