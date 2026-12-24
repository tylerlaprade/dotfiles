"""Runs steps through the daily sync's report helper in a scratch home, with stand-ins for the ledger and GitHub."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

HELPER = Path(__file__).resolve().parents[1] / "scripts/sync/report-once.sh"
ISSUE = "https://github.com/tylerlaprade/agents/issues/"


@final
class ReportOnceTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = self.home / "calls"
        self.state = self.home / "state"
        self.state.write_text("OPEN")
        self.program(
            "scripts/bin/agent-ledger",
            'echo "$1 ${*: -1}" >>"$HOME/calls"\n'
            f'[[ $1 == update ]] || echo "{ISSUE}$(wc -l <"$HOME/calls" | tr -d " ")"\n',
        )
        self.program("gh", 'cat "$HOME/state" 2>/dev/null\n')
        self.program("scutil", "echo Test-Mac\n")

    def program(self, name: str, body: str) -> None:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def step(self, words: str | None, *, watcher: bool = False) -> None:
        failing = "true" if words is None else 'echo "$WORDS" >&2; false'
        self.program("step", failing + "\n")
        script = (
            f'settings_only={int(watcher)}\nsource "{HELPER}"\n'
            'reported_step "macOS settings" "$HOME/step"'
        )
        run = subprocess.run(
            ["/bin/bash", "-uc", script],
            env={
                "HOME": str(self.home),
                "DOTFILES": str(self.home),
                "PATH": f"{self.home}:/usr/bin:/bin",
                "WORDS": "" if words is None else words,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((run.returncode, run.stdout), (0, ""), run.stderr)

    def filed(self) -> list[str]:
        return (
            [line.split()[0] for line in self.calls.read_text().splitlines()]
            if self.calls.exists()
            else []
        )

    def test_the_watcher_files_a_failure_whose_words_keep_changing_once(self) -> None:
        for minute in range(5):
            self.step(f"17:{minute:02d} could not write", watcher=True)
        self.assertEqual(self.filed(), ["feedback"])

    def test_the_whole_sync_adds_changed_words_to_the_open_report(self) -> None:
        self.step("Chrome failed")
        self.step("Chrome failed")
        self.step("Chrome and Codex failed")
        self.step("Chrome and Codex failed")
        calls = self.calls.read_text()
        self.assertEqual(calls.count("feedback "), 1)
        self.assertEqual(calls.count("update It now says:\nChrome and Codex failed"), 1)

    def test_a_failure_after_the_report_closes_files_a_new_one(self) -> None:
        self.step("Chrome failed")
        self.state.write_text("CLOSED")
        self.step("Codex failed")
        self.assertEqual(self.filed(), ["feedback", "feedback"])

    def test_a_step_that_fails_passes_and_fails_keeps_its_open_report(self) -> None:
        for words in ("refused", None, "refused", None):
            self.step(words, watcher=True)
        self.assertEqual(self.filed(), ["feedback"])

    def test_a_dropped_connection_is_reported_only_when_the_next_run_drops_too(
        self,
    ) -> None:
        reset = "Read from remote host ssh.github.com: Connection reset by peer"
        for words in (reset, None, "Read: Operation timed out", None, reset):
            self.step(words)
        self.assertEqual(self.filed(), [])
        self.step("client_loop: send disconnect: Broken pipe")
        self.assertEqual(self.filed(), ["feedback"])

    def test_a_report_whose_state_is_unknown_files_nothing(self) -> None:
        self.step("Chrome failed")
        self.state.unlink()
        self.step("Codex failed")
        self.assertEqual(self.filed(), ["feedback"])


if __name__ == "__main__":
    unittest.main()
