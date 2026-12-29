# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Commits through comment-check.sh, Git's commit-msg hook, in scratch repositories, with reviewers' transcripts in a scratch home."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from typing import final, override

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
HOOK = REPOSITORY / "scripts" / "comment-check.sh"
APPROVE_CODE = REPOSITORY / "scripts" / "approve-code.py"
WORKER = "aaaaaaaa-0000-4000-8000-000000000001"
REVIEWER = "bbbbbbbb-0000-4000-8000-000000000002"
OPUS = "claude-opus-5-6"
SONNET = "claude-sonnet-5-6"
AGENT = f"Agent-Session-Id: {WORKER}\nAgent-Harness: Claude Code\n"
BY_SONNET = f"Change\n\nCo-Authored-By: Claude Sonnet 5.6 <x@example.com>\n{AGENT}"
BY_HAIKU = f"Change\n\nCo-authored-by: Claude Haiku 5.5 <x@example.com>\n{AGENT}"
BY_OPUS = f"Change\n\nCo-Authored-By: Claude Opus 5.6 <x@example.com>\n{AGENT}"
BY_NOBODY_NAMED = f"Change\n\n{AGENT}"
BY_HAND = "Change\n"
ASKS_FOR_REVIEW = "have an Opus or Fable session or subagent run `approve-code`"
ASKS_FOR_THE_MODEL = "add the Co-Authored-By line"


@final
class ApproveCodeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "home"
        self.projects = self.home / ".claude/projects/-Code-work"
        self.projects.mkdir(parents=True)
        self.repository = root / "work"
        self.repository.mkdir()
        self.environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.write("app.py", "".join(f"line_{number} = 1\n" for number in range(30)))
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "base")
        hook = self.repository / ".git/hooks/commit-msg"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\nexec "{HOOK}" "$1"\n')
        hook.chmod(0o755)

    def run_in_repository(
        self, *command: str | Path, folder: str = ".", session: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        named = {} if session is None else {"CLAUDE_CODE_SESSION_ID": session}
        return subprocess.run(
            command,
            cwd=self.repository / folder,
            env=self.environment | named,
            capture_output=True,
            text=True,
            check=False,
        )

    def git(self, *arguments: str) -> str:
        result = self.run_in_repository("git", *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def write(self, path: str, content: str) -> None:
        file = self.repository / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)

    def stage(self, path: str, content: str) -> None:
        self.write(path, content)
        self.git("add", "--", path)

    def commit(self, message: str) -> subprocess.CompletedProcess[str]:
        return self.run_in_repository("git", "commit", "--quiet", "-m", message)

    def assert_committed(self, message: str) -> None:
        result = self.commit(message)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def assert_refused(self, message: str, reason: str) -> str:
        before = self.git("rev-parse", "HEAD")
        result = self.commit(message)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(reason, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        return result.stderr

    def transcript(self, session: str, agent: str | None = None) -> Path:
        if agent is None:
            return self.projects / f"{session}.jsonl"
        folder = self.projects / session / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"agent-{agent}.jsonl"

    def record(self, transcript: Path, *entries: dict[str, object]) -> None:
        with transcript.open("a") as file:
            for entry in entries:
                file.write(json.dumps(entry) + "\n")

    def call(self, model: str, name: str, call: str, command: str) -> dict[str, object]:
        block = {"type": "tool_use", "id": call, "name": name}
        content = [block | {"input": {"command": command}}]
        message = {"model": model, "stop_reason": "tool_use", "content": content}
        return {"type": "assistant", "message": message}

    def result(self, call: str, output: str) -> dict[str, object]:
        block = {"type": "tool_result", "tool_use_id": call, "content": output}
        return {"type": "user", "message": {"role": "user", "content": [block]}}

    def show(self, *paths: str, folder: str = ".") -> tuple[str, str]:
        shown = self.run_in_repository(APPROVE_CODE, *paths, folder=folder)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        found = re.fullmatch(
            r"approve-code --approve ([0-9a-f]{64})", shown.stdout.splitlines()[-1]
        )
        return shown.stdout, "" if found is None else found[1]

    def approve(self, review: str, session: str = REVIEWER) -> None:
        approved = self.run_in_repository(
            APPROVE_CODE, "--approve", review, session=session
        )
        self.assertEqual(approved.returncode, 0, approved.stderr)

    def review(
        self,
        *paths: str,
        model: str = OPUS,
        session: str = REVIEWER,
        agent: str | None = None,
    ) -> str:
        shown, review = self.show(*paths)
        self.record(
            self.transcript(session, agent),
            self.call(model, "Bash", "call-1", "approve-code"),
            self.result("call-1", shown),
            self.call(model, "Bash", "call-2", f"approve-code --approve {review}"),
        )
        self.approve(review, session)
        return shown

    def test_code_by_sonnet_or_haiku_is_refused_until_it_is_reviewed(self) -> None:
        self.stage("app.py", "changed = 1\n")
        for message in (BY_SONNET, BY_HAIKU, BY_OPUS + BY_SONNET.partition("\n\n")[2]):
            with self.subTest(message=message):
                refusal = self.assert_refused(message, ASKS_FOR_REVIEW)
                self.assertTrue(refusal.endswith(": app.py\n"), refusal)

    def test_commits_without_sonnet_or_haiku_go_through_untouched(self) -> None:
        for number, message in enumerate((BY_OPUS, BY_NOBODY_NAMED, BY_HAND)):
            with self.subTest(message=message):
                self.stage("app.py", f"changed = {number}\n")
                self.assert_committed(message)
                self.assertEqual(
                    self.git("log", "-1", "--format=%B").strip(), message.strip()
                )

    def test_a_reviewed_change_is_committed_and_names_its_reviewer(self) -> None:
        for agent in (None, "a1b2"):
            with self.subTest(agent=agent):
                self.stage("app.py", f"changed = '{agent}'\n")
                shown = self.review(agent=agent)
                self.assertIn(f"+changed = '{agent}'", shown)
                self.assertIn("run it the way it will be used", shown)
                self.assert_committed(BY_SONNET)
                self.assertIn(
                    f"\nAgent-Review: {OPUS} {REVIEWER}\n",
                    self.git("log", "-1", "--format=%B"),
                )

    def test_a_review_of_unstaged_and_new_paths_covers_their_commit(self) -> None:
        self.write("app.py", "changed = 1\n")
        self.write('odd dir/n\u00e9w "file".py', "new = 1\n")
        self.write("other.py", "someone_elses = 1\n")
        shown = self.review("app.py", "odd dir")
        self.assertNotIn("someone_elses", shown)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        self.git("add", "app.py", "odd dir")
        self.assert_committed(BY_SONNET)

    def test_a_review_from_a_subfolder_names_the_same_files(self) -> None:
        self.write("deep/tool.py", "new = 1\n")
        self.assertEqual(
            self.show("tool.py", folder="deep")[1], self.show("deep/tool.py")[1]
        )

    def test_an_edit_after_the_review_needs_another(self) -> None:
        self.stage("app.py", "if ready:\n    first()\n    second()\n")
        self.stage("other.py", "same = 1\n")
        self.review()
        self.stage("app.py", "if ready:\n    first()\nsecond()\n")
        refusal = self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)
        self.assertTrue(refusal.endswith(": app.py\n"), refusal)

    def test_a_review_holds_when_other_lines_of_the_file_moved(self) -> None:
        lines = (self.repository / "app.py").read_text()
        self.write("app.py", lines.replace("line_25 = 1", "line_25 = 2"))
        self.review("app.py")
        self.stage("app.py", "added = 1\n" + lines)
        self.assert_committed(BY_OPUS)
        self.stage(
            "app.py", "added = 1\n" + lines.replace("line_25 = 1", "line_25 = 2")
        )
        self.assert_committed(BY_SONNET)

    def test_a_deleted_file_and_a_mode_change_need_a_review(self) -> None:
        self.git("update-index", "--chmod=+x", "app.py")
        self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)
        self.git("rm", "--quiet", "--force", "app.py")
        self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)

    def test_an_approval_by_sonnet_counts_for_nothing(self) -> None:
        self.stage("app.py", "changed = 1\n")
        self.review(model=SONNET)
        self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)

    def test_an_approval_without_receiving_the_change_counts_for_nothing(self) -> None:
        self.stage("app.py", "changed = 1\n")
        _, review = self.show()
        for name, output in (("Bash", None), ("Agent", f"approve {review}")):
            with self.subTest(name=name):
                transcript = self.transcript(REVIEWER)
                transcript.unlink(missing_ok=True)
                if output is not None:
                    self.record(
                        transcript,
                        self.call(OPUS, name, "call-1", "ask"),
                        self.result("call-1", output),
                    )
                command = f"approve-code --approve {review}"
                self.record(transcript, self.call(OPUS, "Bash", "call-2", command))
                self.approve(review)
                self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)

    def test_reading_the_change_and_approving_again_makes_up_for_a_blind_approval(
        self,
    ) -> None:
        self.stage("app.py", "changed = 1\n")
        _, review = self.show()
        command = f"approve-code --approve {review}"
        self.record(
            self.transcript(REVIEWER), self.call(OPUS, "Bash", "call-0", command)
        )
        self.approve(review)
        self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)
        self.review()
        self.assert_committed(BY_SONNET)

    def test_a_review_line_typed_by_hand_counts_for_nothing(self) -> None:
        self.stage("app.py", "changed = 1\n")
        self.assert_refused(
            f"{BY_SONNET}Agent-Review: {OPUS} {REVIEWER}\n", ASKS_FOR_REVIEW
        )

    def test_the_commit_waits_for_a_transcript_written_a_moment_later(self) -> None:
        self.stage("app.py", "changed = 1\n")
        shown, review = self.show()
        self.approve(review)
        command = f"approve-code --approve {review}"
        writer = threading.Timer(
            1,
            self.record,
            (
                self.transcript(REVIEWER),
                self.call(OPUS, "Bash", "call-1", "approve-code"),
                self.result("call-1", shown),
                self.call(OPUS, "Bash", "call-2", command),
            ),
        )
        writer.start()
        self.addCleanup(writer.join)
        self.assert_committed(BY_SONNET)

    def test_prose_and_a_new_message_need_no_review(self) -> None:
        self.stage("notes.md", "Notes\n")
        self.assert_committed(BY_SONNET)
        self.git("commit", "--quiet", "--amend", "-m", BY_SONNET + "Reworded: yes\n")

    def test_a_first_commit_needs_a_review_too(self) -> None:
        self.git("switch", "--quiet", "--orphan", "fresh")
        self.stage("first.py", "new = 1\n")
        result = self.commit(BY_SONNET)
        self.assertIn(ASKS_FOR_REVIEW, result.stderr)
        self.review()
        self.assert_committed(BY_SONNET)

    def test_a_merge_needs_a_review_only_where_it_matches_neither_side(self) -> None:
        for branch, content in (("theirs", "theirs = 1\n"), ("main", "ours = 1\n")):
            if branch != "main":
                self.git("switch", "--quiet", "-c", branch)
            else:
                self.git("switch", "--quiet", branch)
            self.stage(f"{branch}.py", content)
            self.stage("app.py", content)
            self.assert_committed(BY_OPUS)
        self.run_in_repository("git", "merge", "--no-commit", "theirs")
        self.stage("app.py", "both = 1\n")
        refusal = self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)
        self.assertTrue(refusal.endswith(": app.py\n"), refusal)
        self.assertNotIn("theirs.py", self.review())
        self.assert_committed(BY_SONNET)

    def test_an_unsigned_commit_is_refused_while_sonnet_works_in_its_session(
        self,
    ) -> None:
        self.stage("app.py", "changed = 1\n")
        self.record(
            self.transcript(WORKER), self.call(OPUS, "Bash", "call-1", "git commit")
        )
        subagent = self.transcript(WORKER, "a1b2")
        self.record(subagent, self.call(SONNET, "Bash", "call-2", "git commit"))
        self.record(subagent, self.result("call-2", "x" * 200_000))
        self.assert_refused(BY_NOBODY_NAMED, ASKS_FOR_THE_MODEL)
        answer = {"model": SONNET, "stop_reason": "end_turn", "content": "Done."}
        self.record(subagent, {"type": "assistant", "message": answer})
        self.assert_committed(BY_NOBODY_NAMED)
        self.stage("app.py", "changed = 2\n")
        self.record(
            self.transcript(WORKER), self.call(SONNET, "Bash", "call-3", "git commit")
        )
        self.assert_refused(BY_NOBODY_NAMED, ASKS_FOR_THE_MODEL)

    def test_a_subagent_the_sessions_last_restart_ended_is_not_at_work(self) -> None:
        self.stage("app.py", "changed = 1\n")
        subagent = self.transcript(WORKER, "a1b2")
        self.record(subagent, self.call(SONNET, "Bash", "call-1", "git commit"))
        written = subagent.stat().st_mtime
        sessions = self.home / ".claude/sessions"
        sessions.mkdir()
        for started, refused in ((written - 60, True), (written + 60, False)):
            with self.subTest(refused=refused):
                record = {"sessionId": WORKER, "startedAt": int(started * 1000)}
                (sessions / "4242.json").write_text(json.dumps(record))
                if refused:
                    self.assert_refused(BY_NOBODY_NAMED, ASKS_FOR_THE_MODEL)
                else:
                    self.assert_committed(BY_NOBODY_NAMED)

    def test_only_a_claude_session_approves_and_only_a_shown_change(self) -> None:
        self.stage("app.py", "changed = 1\n")
        _, review = self.show()
        for arguments, session in (
            (review, None),
            ("0" * 64, REVIEWER),
            ("../x", REVIEWER),
        ):
            with self.subTest(arguments=arguments, session=session):
                result = self.run_in_repository(
                    APPROVE_CODE, "--approve", arguments, session=session
                )
                self.assertEqual(result.returncode, 1)
        self.assert_refused(BY_SONNET, ASKS_FOR_REVIEW)


if __name__ == "__main__":
    unittest.main()
