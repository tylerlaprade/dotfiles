"""Runs Git's agent-trailers hook on a message file, with a scratch home holding the session records and leads."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

from scripts.agent_session import Harness

HOOK = Path(__file__).resolve().parents[1] / "scripts" / "agent-trailers.sh"
MARKS = frozenset(harness.mark for harness in Harness)
CLAUDE_PID = "4100"
RECORD = {
    "sessionId": "b627",
    "name": "Commit forensics",
    "cwd": "/Users/tyler/Code/dotfiles",
}
CLAUDE_TRAILERS = """Agent-Session: Commit forensics
Agent-Session-Id: b627
Agent-Lead: Bossman Pro
Agent-Harness: Claude Code
"""


@final
class AgentTrailersTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.message = self.home / "COMMIT_EDITMSG"
        self.message.write_text("Fix the thing\n")
        sessions = self.home / ".claude" / "sessions"
        sessions.mkdir(parents=True)
        (sessions / f"{CLAUDE_PID}.json").write_text(json.dumps(RECORD))
        self.leads = (
            self.home
            / ".local"
            / "share"
            / "agents"
            / "current"
            / "bossman"
            / "bin"
            / "leads"
        )
        self.leads.parent.mkdir(parents=True)

    def write_leads(self, body: str) -> None:
        self.leads.write_text(f"#!/bin/sh\n{body}\n")
        self.leads.chmod(0o755)

    def run_hook(self, *marks: tuple[str, str]) -> subprocess.CompletedProcess[str]:
        environ = {
            name: value for name, value in os.environ.items() if name not in MARKS
        }
        return subprocess.run(
            [HOOK, self.message, "message"],
            env={**environ, "HOME": str(self.home), **dict(marks)},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_a_commit_with_no_agent_mark_is_left_alone(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual(self.message.read_text(), "Fix the thing\n")

    def test_an_agent_commit_names_its_session_lead_and_harness(self) -> None:
        self.write_leads(
            '[ "$*" = "owner b627 Commit forensics /Users/tyler/Code/dotfiles" ] && echo Bossman Pro'
        )
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertEqual(
            self.message.read_text(), f"Fix the thing\n\n{CLAUDE_TRAILERS}"
        )

    def test_every_verified_harness_mark_reaches_the_trailers(self) -> None:
        self.write_leads("echo Bossman Pro")
        for harness in Harness:
            if harness.mark is None:
                continue
            with self.subTest(harness=harness.label):
                self.message.write_text("Fix the thing\n")
                self.run_hook((harness.mark, CLAUDE_PID))
                self.assertIn(
                    f"Agent-Harness: {harness.label}\n", self.message.read_text()
                )

    def test_an_unavailable_native_title_is_reported_instead_of_omitted(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.assertEqual(
            self.run_hook(("GROK_SESSION_ID", "grok-thread")).returncode, 0
        )
        self.assertIn(
            "Agent-Session: unknown (Grok supplied no session name)\n",
            self.message.read_text(),
        )
        self.assertIn("Agent-Session-Id: grok-thread\n", self.message.read_text())

    def test_running_again_adds_no_second_copy(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.run_hook(("CLAUDE_PID", CLAUDE_PID))
        self.run_hook(("CLAUDE_PID", CLAUDE_PID))
        self.assertEqual(
            self.message.read_text(), f"Fix the thing\n\n{CLAUDE_TRAILERS}"
        )

    def test_a_missing_agents_checkout_leaves_the_lead_unknown_and_commits(
        self,
    ) -> None:
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertIn(
            f"Agent-Lead: unknown ({self.leads} did not run: No such file or directory)\n",
            self.message.read_text(),
        )

    def test_a_broken_leads_registry_leaves_the_lead_unknown_and_commits(self) -> None:
        self.write_leads(
            "echo 'leads.RegistryError: leads.json needs exactly one lead with no parent' >&2; exit 1"
        )
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertIn(
            "Agent-Lead: unknown (leads owner exited 1: leads.RegistryError: leads.json needs exactly one lead with no parent)\n",
            self.message.read_text(),
        )

    def test_a_failure_to_write_the_trailers_is_reported_and_never_stops_the_commit(
        self,
    ) -> None:
        self.write_leads("echo Bossman Pro")
        self.message.unlink()
        result = self.run_hook(("CLAUDE_PID", CLAUDE_PID))
        self.assertEqual(result.returncode, 0)
        self.assertIn(
            "agent-trailers: could not add the agent trailers; committing without them",
            result.stderr,
        )


if __name__ == "__main__":
    unittest.main()
