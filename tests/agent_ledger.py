from __future__ import annotations

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, override
from unittest import mock

from scripts.agent_session import Session as NativeSession

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from types import ModuleType

REPOSITORY = Path(__file__).resolve().parents[1]
LEDGER = REPOSITORY / "scripts" / "agent-ledger.py"
decode: Callable[[str], object] = json.loads


class Session(Protocol):
    name: str
    id: str
    harness: str


class Ledger(Protocol):
    def find_session(
        self,
        as_name: str | None,
        environ: Mapping[str, str],
        claude_sessions: Path,
        codex_threads: Path,
        /,
    ) -> Session: ...

    def verified_owner(self, session_id: str, name: str, harness: str) -> Session: ...

    def deliver_submission(
        self, path: Path, submission: dict[str, object], /
    ) -> None: ...

    def owner_roles(self) -> dict[str, object]: ...

    def claim(self, args: argparse.Namespace) -> None: ...

    def update(self, args: argparse.Namespace) -> None: ...

    def mark_checked(self, args: argparse.Namespace) -> None: ...

    def mine(
        self, item: dict[str, object], session: Session, roles: dict[str, object]
    ) -> bool: ...

    def relabel(
        self,
        labels: Sequence[str],
        *,
        owner: str | None = None,
        waiting: bool | None = None,
    ) -> list[str]: ...

    def signed(self, note: str, session: Session, /) -> str: ...

    def entry(self, issue: dict[str, object], /) -> dict[str, object]: ...

    def describe(self, item: dict[str, object], now: datetime, /) -> str: ...

    def one_line(self, text: str, what: str, /) -> str: ...

    def checkable(self, source: str, /) -> bool: ...

    def parser(self) -> argparse.ArgumentParser: ...


class UpdateArgs(argparse.Namespace):
    waiting: bool | None = None


def load_ledger() -> Ledger:
    spec = spec_from_file_location("agent_ledger", LEDGER)
    if spec is None or spec.loader is None:
        raise ImportError(LEDGER)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Ledger", module)


ledger = load_ledger()
find_session = ledger.find_session
relabel = ledger.relabel
entry = ledger.entry
describe = ledger.describe
one_line = ledger.one_line
checkable = ledger.checkable
parser = ledger.parser


class SessionName(unittest.TestCase):
    claude: Path
    codex: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.claude = Path(folder.name) / "sessions"
        self.claude.mkdir()
        self.codex = Path(folder.name) / "session_index.jsonl"

    def find(self, environ: Mapping[str, str], as_name: str | None = None) -> str:
        with mock.patch("agent_session.program_of", return_value=None):
            return find_session(as_name, environ, self.claude, self.codex).name

    def test_claude_session_name_comes_from_its_pid_file(self) -> None:
        (self.claude / "123.json").write_text(
            json.dumps({"pid": 123, "sessionId": "abc", "name": "Hex"})
        )
        self.assertEqual(self.find({"CLAUDE_PID": "123"}), "Hex")

    def test_codex_thread_takes_its_latest_name(self) -> None:
        rows = [
            {"id": "t1", "thread_name": "First name"},
            {"id": "t2", "thread_name": "Other thread"},
            {"id": "t1", "thread_name": "Renamed"},
        ]
        self.codex.write_text(
            "\n".join(json.dumps(row) for row in rows) + '\n{"id": "t1", "thr'
        )
        self.assertEqual(self.find({"CODEX_THREAD_ID": "t1"}), "Renamed")

    def test_as_names_the_session_without_looking(self) -> None:
        self.assertEqual(self.find({}, "Grok helper"), "Grok helper")

    def test_an_alias_keeps_the_actual_native_thread_identity(self) -> None:
        self.codex.write_text(
            json.dumps({"id": "t1", "thread_name": "Different title"}) + "\n"
        )
        with mock.patch("agent_session.program_of", return_value=None):
            selected = find_session(
                "Role name", {"CODEX_THREAD_ID": "t1"}, self.claude, self.codex
            )
        self.assertEqual(selected.name, "Role name")
        self.assertEqual(selected.id, "t1")

    def test_unnamed_native_session_keeps_identity_without_requiring_a_rename(
        self,
    ) -> None:
        with mock.patch.object(
            ledger,
            "current_session",
            return_value=NativeSession("Codex", "unnamed-native", "", "/workspace"),
        ):
            found = find_session(
                None, {"CODEX_THREAD_ID": "unnamed-native"}, self.claude, self.codex
            )
        self.assertEqual(found.name, "unnamed-native")
        self.assertEqual(found.id, "unnamed-native")

    def test_a_session_with_no_name_is_refused(self) -> None:
        (self.claude / "123.json").write_text(json.dumps({"pid": 123}))
        with self.assertRaises(SystemExit):
            self.find({"CLAUDE_PID": "123"})
        with self.assertRaises(SystemExit):
            self.find({})


class Labels(unittest.TestCase):
    labels: Sequence[str] = ("owner:Hex", "project:dotfiles", "feedback")

    def test_new_owner_replaces_the_old_one(self) -> None:
        self.assertEqual(
            relabel(self.labels, owner="Flint"),
            ["project:dotfiles", "feedback", "owner:Flint"],
        )

    def test_waiting_is_added_and_removed(self) -> None:
        waiting = relabel(self.labels, waiting=True)
        self.assertEqual(waiting, [*self.labels, "waiting"])
        self.assertEqual(relabel(waiting, waiting=False), list(self.labels))
        self.assertEqual(relabel(waiting), waiting)


class Listing(unittest.TestCase):
    def issue(self, *labels: str, comments: Sequence[str] = ()) -> dict[str, object]:
        return {
            "number": 7,
            "title": "Post the OpenCode comment",
            "url": "https://github.com/tylerlaprade/agents/issues/7",
            "labels": [{"name": label} for label in labels],
            "updatedAt": "2026-11-28T12:00:00Z",
            "comments": [{"body": body} for body in comments],
        }

    def test_waiting_issue_shows_owner_age_and_what_it_waits_on(self) -> None:
        item = entry(
            self.issue(
                "owner:Hex",
                "project:hex",
                "waiting",
                comments=[
                    "Check: card:opencode-comment\n\nStarted",
                    "Waits on Tyler's review\n\n— Hex",
                ],
            )
        )
        self.assertEqual(
            describe(item, datetime(2026, 12, 1, 12, tzinfo=UTC)),
            "#7 [Hex] waiting in hex, quiet 3d: Post the OpenCode comment\n"
            "    latest: Waits on Tyler's review\n"
            "    check: card:opencode-comment",
        )

    def test_an_item_names_who_wrote_its_latest_check(self) -> None:
        marker = '<!-- agent-owner {"kind": "author", "name": "Flint", "id": "x"} -->'
        item = entry(
            self.issue(
                "owner:Hex",
                comments=[
                    "Check: #5\n\nStarted\n\n— Hex",
                    f"Check: #6\n\nMoved\n\n{marker}",
                ],
            )
        )
        self.assertEqual(item["check"], "#6")
        self.assertEqual(item["check_by"], "Flint")
        self.assertEqual(item["latest"], "Moved")

    def test_an_item_lists_the_worker_sessions_its_notes_name(self) -> None:
        first, second = (
            f"0a000000-0000-4000-8000-00000000000{digit}" for digit in "12"
        )
        issue = self.issue("owner:Hex")
        issue["comments"] = [
            {"body": body, "createdAt": f"2026-12-31T12:0{minute}:00Z"}
            for minute, body in enumerate(
                (
                    f"Check: `last-messages {first} 1`\n\nStarted",
                    f"Worker: Flint ({second}, Claude Opus, high)",
                    f"Check: `last-messages {first} 1`\n\nMoved",
                    "Worker: Moss (, Claude Opus)",
                    "Check: `last-messages 0a000000-0000-4000-8000-000000000003 1 --tyler`",
                    "The worker (0a000000-0000-4000-8000-000000000004) is done",
                )
            )
        ]
        self.assertEqual(
            entry(issue)["workers"],
            [
                {"session": first, "since": "2026-12-31T12:00:00Z"},
                {"session": second, "since": "2026-12-31T12:01:00Z"},
            ],
        )

    def test_a_checked_update_lists_the_note_and_the_source_separately(self) -> None:
        item = entry(
            self.issue(
                "owner:Hex",
                "waiting",
                comments=[
                    "Check: #5\n\nWaiting for the first draft.",
                    "Check: #6\nCheck: #7\n\nWaiting for the second draft.\nMore detail.\n\n— Hex",
                ],
            )
        )
        self.assertEqual(item["latest"], "Waiting for the second draft.")
        self.assertEqual(item["check"], "#6")
        text = describe(item, datetime(2026, 12, 1, 12, tzinfo=UTC))
        self.assertIn("latest: Waiting for the second draft.", text)
        self.assertEqual(text.count("#6"), 1)

    def test_an_ownership_receipt_does_not_hide_the_last_progress_note(self) -> None:
        marker = '<!-- agent-owner {"kind":"owner","name":"Flint","id":"s","harness":"codex"} -->'
        receipts = [
            "Check: #8",
            marker,
            f"From Flint, Codex thread s, in /tmp/work.\n\n{marker}",
        ]
        item = entry(
            self.issue("owner:Flint", comments=["The draft is ready.", *receipts])
        )
        self.assertEqual(item["latest"], "The draft is ready.")
        self.assertEqual(item["owner_session"], "s")
        self.assertEqual(item["check"], "#8")
        self.assertIsNone(entry(self.issue(comments=receipts))["latest"])

    def test_a_plain_note_that_opens_with_from_survives(self) -> None:
        text = "From the editor, the second preview is easier to use."
        self.assertEqual(entry(self.issue(comments=[text]))["latest"], text)

    def test_an_item_with_no_source_says_nobody_can_check_it(self) -> None:
        item = entry(self.issue("owner:Hex", comments=["Tyler will look later"]))
        self.assertIsNone(item["check"])
        self.assertTrue(
            describe(item, datetime(2026, 12, 1, 12, tzinfo=UTC)).endswith(
                "\n    check: none, so nobody can check what it claims"
            )
        )

    def test_feedback_without_owner_is_untriaged(self) -> None:
        item = entry(self.issue("feedback", "project:dotfiles"))
        self.assertEqual(item["status"], "untriaged feedback")
        self.assertIsNone(item["owner"])
        self.assertIsNone(item["latest"])

    def test_owner_identity_comes_from_the_matching_ownership_record(self) -> None:
        issue = self.issue(
            "owner:Role",
            comments=[
                'Changed\n\n<!-- agent-owner {"name":"Role","id":"native-thread"} -->',
                'Another actor\n\n<!-- agent-owner {"name":"Other","id":"other-thread"} -->',
            ],
        )
        self.assertEqual(entry(issue)["owner_session"], "native-thread")


class NativeOwnershipTest(unittest.TestCase):
    def test_same_native_id_in_another_harness_never_inherits_verified_owner_or_successor(
        self,
    ) -> None:
        actor = self.session("Bossman Pro", "same-native-id", "Grok")
        item: dict[str, object] = {
            "owner": "Bossman Pro",
            "owner_session": "same-native-id",
            "owner_harness": "codex",
            "owner_state": "verified",
        }
        self.assertFalse(ledger.mine(item, actor, {}))
        old: dict[str, object] = {
            "owner": "Old owner",
            "owner_session": "old",
            "owner_harness": "codex",
            "owner_state": "verified",
        }
        roles: dict[str, object] = {
            "old": {
                "harness": "codex",
                "state": "retired",
                "successorSessionId": "same-native-id",
                "successorHarness": "codex",
            }
        }
        self.assertFalse(ledger.mine(old, actor, roles))
        self.assertTrue(
            ledger.mine(old, self.session("Bossman Pro", "same-native-id"), roles)
        )

    def test_missing_owner_or_successor_harness_stays_unverified_despite_same_id_and_name(
        self,
    ) -> None:
        actor = self.session("Role", "same-native-id")
        item: dict[str, object] = {
            "owner": "Role",
            "owner_session": "same-native-id",
            "owner_state": "verified",
        }
        self.assertFalse(ledger.mine(item, actor, {}))
        issue: dict[str, object] = {
            "number": 1,
            "title": "Task",
            "url": "https://example.com/1",
            "updatedAt": "2026-12-09T15:00:00Z",
            "labels": [{"name": "owner:Role"}],
            "comments": [],
            "body": '<!-- agent-owner {"name":"Role","id":"same-native-id"} -->',
        }
        parsed = entry(issue)
        self.assertEqual(parsed["owner_state"], "unresolved")
        self.assertFalse(ledger.mine(parsed, actor, {}))
        old: dict[str, object] = {
            "owner": "Old",
            "owner_session": "old",
            "owner_harness": "codex",
        }
        self.assertFalse(
            ledger.mine(
                old,
                actor,
                {
                    "old": {
                        "harness": "codex",
                        "state": "retired",
                        "successorSessionId": "same-native-id",
                    }
                },
            )
        )

    def session(self, name: str, identifier: str, harness: str = "Codex") -> Session:
        constructor = cast(
            "Callable[...,Session]", vars(cast("ModuleType", ledger))["Session"]
        )
        return constructor(name, "", identifier, harness)

    def test_a_file_check_names_the_mac_that_recorded_it(self) -> None:
        session = self.session("Rook", "worker")
        for source, host in (
            (__file__, socket.gethostname()),
            ("~/log", socket.gethostname()),
            ("owner/repo#1", None),
        ):
            note = ledger.signed(f"Check: {source}\n\nWorking", session)
            item = entry(Listing().issue("owner:Rook", comments=[note]))
            self.assertEqual(item["check_host"], host)
            self.assertEqual(item["latest"], "Working")

    def test_missing_successor_edge_cannot_take_namespace_from_mutable_destination(
        self,
    ) -> None:
        item: dict[str, object] = {
            "owner": "Old",
            "owner_session": "old",
            "owner_harness": "codex",
            "owner_state": "verified",
        }
        for destination in ("codex", "grok"):
            with self.subTest(destination=destination):
                roles: dict[str, object] = {
                    "old": {
                        "harness": "codex",
                        "state": "retired",
                        "successorSessionId": "same-id",
                    },
                    "same-id": {
                        "harness": destination,
                        "lead": "Role",
                        "state": "active",
                    },
                }
                self.assertFalse(
                    ledger.mine(item, self.session("Role", "same-id"), roles)
                )
                self.assertFalse(
                    ledger.mine(item, self.session("Role", "same-id", "Grok"), roles)
                )

    def test_explicit_cross_harness_successor_edge_preserves_exact_new_owner(
        self,
    ) -> None:
        item: dict[str, object] = {
            "owner": "Old",
            "owner_session": "old",
            "owner_harness": "codex",
            "owner_state": "verified",
        }
        roles: dict[str, object] = {
            "old": {
                "harness": "codex",
                "state": "retired",
                "successorSessionId": "same-id",
                "successorHarness": "grok",
            },
            "same-id": {"harness": "codex", "lead": "Unrelated", "state": "candidate"},
        }
        self.assertTrue(
            ledger.mine(item, self.session("Role", "same-id", "Grok"), roles)
        )
        self.assertFalse(ledger.mine(item, self.session("Role", "same-id"), roles))

    def test_owner_backfill_requires_exact_provider_identity_and_preserves_label(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "leads"
            helper.touch()
            result = subprocess.CompletedProcess(
                [str(helper), "resolve", "native-root"],
                0,
                json.dumps(
                    {
                        "sessionId": "native-root",
                        "harness": "codex",
                        "name": "Bossman Pro",
                    }
                ),
                "",
            )
            with (
                mock.patch.object(ledger, "LEADS", helper),
                mock.patch("subprocess.run", return_value=result),
            ):
                owner = ledger.verified_owner(
                    "native-root", "Bossman portability", "Codex"
                )
                self.assertEqual(owner.id, "native-root")
                self.assertEqual(owner.name, "Bossman portability")
                failure = cast(
                    "type[Exception]", vars(cast("ModuleType", ledger))["LedgerError"]
                )
                with self.assertRaisesRegex(failure, "different"):
                    ledger.verified_owner(
                        "another-native", "Bossman portability", "codex"
                    )
                with self.assertRaisesRegex(failure, "different"):
                    ledger.verified_owner("native-root", "Bossman portability", "grok")

    def test_an_owner_running_on_the_other_mac_is_verified_from_its_sessions(
        self,
    ) -> None:
        def leads(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            if command[1] == "resolve":
                return subprocess.CompletedProcess(command, 75, "", "not on this Mac")
            self.assertEqual(command[1:], ["sessions", "--hosts"])
            there = {"sessionId": "air-thread", "harness": "codex"}
            local_records: dict[str, object] = {}
            hosts = {
                "nodes": [
                    {"host": "local", "records": local_records},
                    {"host": "air", "records": {"air-thread": there}},
                ],
                "degraded": [{"host": "mini", "error": "timed out"}],
            }
            return subprocess.CompletedProcess(command, 0, json.dumps(hosts), "")

        failure = cast(
            "type[Exception]", vars(cast("ModuleType", ledger))["LedgerError"]
        )
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "leads"
            helper.touch()
            with (
                mock.patch.object(ledger, "LEADS", helper),
                mock.patch("subprocess.run", side_effect=leads),
            ):
                owner = ledger.verified_owner("air-thread", "Game loop", "codex")
                self.assertEqual((owner.id, owner.name), ("air-thread", "Game loop"))
                with self.assertRaisesRegex(failure, "different"):
                    ledger.verified_owner("air-thread", "Game loop", "claude")
                with self.assertRaisesRegex(failure, "mini could not be asked"):
                    ledger.verified_owner("gone", "Game loop", "codex")

    def test_current_native_root_keeps_401_despite_its_old_owner_label(self) -> None:
        root = "01a25b5d-9a20-78b0-aa79-5c96a8dd17de"
        session = self.session("Bossman Pro", root)
        self.assertTrue(
            ledger.mine(
                {
                    "number": 401,
                    "owner": "Bossman portability",
                    "owner_session": root,
                    "owner_harness": "codex",
                },
                session,
                {},
            )
        )
        self.assertFalse(
            ledger.mine(
                {
                    "owner": "Bossman Pro",
                    "owner_session": "different-native",
                    "owner_harness": "codex",
                },
                session,
                {},
            )
        )

    def test_only_exact_retired_successor_coverage_carries_old_ownership(self) -> None:
        session = self.session("Bossman Pro", "current")
        item: dict[str, object] = {
            "owner": "Old display label",
            "owner_session": "old",
            "owner_harness": "codex",
        }
        self.assertTrue(
            ledger.mine(
                item,
                session,
                {
                    "old": {
                        "state": "retired",
                        "harness": "codex",
                        "successorSessionId": "current",
                        "successorHarness": "codex",
                    }
                },
            )
        )
        self.assertFalse(
            ledger.mine(
                item,
                session,
                {
                    "old": {
                        "state": "candidate",
                        "harness": "codex",
                        "successorSessionId": "current",
                        "successorHarness": "codex",
                    }
                },
            )
        )

    def test_proxy_authorship_cannot_replace_owner_and_unverified_handoff_cannot_reuse_stale_id(
        self,
    ) -> None:
        issue: dict[str, object] = {
            "number": 401,
            "title": "Task",
            "url": "https://example.com/401",
            "updatedAt": "2026-12-09T15:00:00Z",
            "labels": [{"name": "owner:Role"}],
            "body": '<!-- agent-owner {"kind":"owner","name":"Role","id":"actual-owner"} -->',
            "comments": [
                {
                    "body": '<!-- agent-owner {"kind":"author","name":"Role","id":"proxy-writer"} -->'
                }
            ],
        }
        self.assertEqual(entry(issue)["owner_session"], "actual-owner")
        comments = cast("list[dict[str,object]]", issue["comments"])
        comments.append(
            {"body": '<!-- agent-owner {"kind":"owner","name":"Role","id":null} -->'}
        )
        unresolved = entry(issue)
        self.assertIsNone(unresolved["owner_session"])
        self.assertEqual(unresolved["owner_state"], "unresolved")
        self.assertFalse(
            ledger.mine(unresolved, self.session("Role", "different-native"), {})
        )

    def test_malformed_array_marker_is_unresolved_and_missing_provider_is_explicit(
        self,
    ) -> None:
        issue: dict[str, object] = {
            "number": 401,
            "title": "Task",
            "url": "https://example.com/401",
            "updatedAt": "2026-12-09T15:00:00Z",
            "labels": [{"name": "owner:Role"}],
            "body": "<!-- agent-owner [] -->",
            "comments": [],
        }
        found = entry(issue)
        self.assertEqual(found["owner_state"], "unresolved")
        self.assertFalse(ledger.mine(found, self.session("Role", "native"), {}))
        failure = cast(
            "type[Exception]", vars(cast("ModuleType", ledger))["LedgerError"]
        )
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(ledger, "LEADS", Path(folder) / "absent"),
            self.assertRaisesRegex(failure, "missing"),
        ):
            ledger.owner_roles()

    def named_only(self) -> dict[str, object]:
        return {
            "number": 401,
            "title": "Task",
            "html_url": "https://example.com/401",
            "url": "https://example.com/401",
            "updatedAt": "2026-12-09T15:00:00Z",
            "labels": [{"name": "owner:Bossman"}],
            "body": "",
            "comments": [
                {
                    "body": '\n\n<!-- agent-owner {"kind": "owner", "name": "Bossman", "id": null, "harness": null} -->'
                }
            ],
        }

    def acting(
        self, issue: dict[str, object], session: Session, arguments: list[str]
    ) -> list[str]:
        posted: list[str] = []

        def exchange(
            method: str, _path: str, data: dict[str, object] | None = None
        ) -> dict[str, object]:
            if method == "POST" and data is not None:
                posted.append(str(data["body"]))
                cast("list[dict[str, object]]", issue["comments"]).append(
                    {"body": str(data["body"])}
                )
            return issue

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            mock.patch.object(ledger, "find_session", return_value=session),
            mock.patch.object(ledger, "item_history", return_value=issue),
            mock.patch.object(ledger, "api", side_effect=exchange),
            mock.patch.object(ledger, "owner_roles", return_value={}),
            mock.patch.object(ledger, "CHECKED", folder / "checked.json"),
            redirect_stdout(io.StringIO()),
        ):
            arguments_parsed = parser().parse_args(arguments)
            if arguments[0] == "checked":
                ledger.mark_checked(arguments_parsed)
            else:
                ledger.update(arguments_parsed)
        return posted

    def test_the_first_session_named_as_a_bare_name_owner_binds_itself(
        self,
    ) -> None:
        issue = self.named_only()
        self.assertEqual(entry(issue)["owner_state"], "unresolved")
        with self.assertRaises(SystemExit):
            self.acting(
                issue, self.session("Queen", "queen-native"), ["checked", "401"]
            )
        self.assertEqual(entry(issue)["owner_state"], "unresolved")
        posted = self.acting(
            issue, self.session("Bossman", "bossman-native"), ["checked", "401"]
        )
        self.assertEqual(len(posted), 1)
        bound = entry(issue)
        self.assertEqual(
            (bound["owner_state"], bound["owner_session"], bound["owner_harness"]),
            ("verified", "bossman-native", "codex"),
        )

    def test_a_bound_owner_is_never_rebound_by_another_session_of_that_name(
        self,
    ) -> None:
        issue = self.named_only()
        self.acting(
            issue,
            self.session("Bossman", "first-native"),
            ["update", "401", "Built the first half"],
        )
        self.assertEqual(entry(issue)["owner_session"], "first-native")
        second = self.session("Bossman", "second-native")
        with self.assertRaises(SystemExit):
            self.acting(issue, second, ["checked", "401"])
        posted = self.acting(issue, second, ["update", "401", "Built the second half"])
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0].startswith("Built the second half"))
        self.assertEqual(entry(issue)["owner_session"], "first-native")

    def test_claim_barrier_survives_failed_label_patch(self) -> None:
        self.assignment_failure("claim", "PATCH")

    def test_reassignment_barrier_survives_failed_final_comment(self) -> None:
        self.assignment_failure("update", "final-comment")

    def assignment_failure(self, operation: str, fail_at: str) -> None:
        failure = cast(
            "type[Exception]", vars(cast("ModuleType", ledger))["LedgerError"]
        )
        issue: dict[str, object] = {
            "number": 401,
            "title": "Task",
            "html_url": "https://example.com/401",
            "url": "https://example.com/401",
            "updatedAt": "2026-12-09T15:00:00Z",
            "labels": [{"name": "owner:Same"}],
            "body": '<!-- agent-owner {"name":"Same","id":"old-native"} -->',
            "comments": [],
        }
        comments = cast("list[dict[str,object]]", issue["comments"])
        if operation == "update":
            comments.append(
                {"body": '<!-- agent-owner {"name":"New","id":"stale-native"} -->'}
            )
        calls: list[str] = []

        def exchange(
            method: str, path: str, data: dict[str, object] | None = None
        ) -> dict[str, object]:
            if method == "GET":
                return issue
            if method == "PATCH":
                calls.append("labels")
                if fail_at == "PATCH":
                    raise failure("simulated label failure")
                if data is None:
                    raise AssertionError("Missing label payload")
                issue["labels"] = [
                    {"name": str(label)}
                    for label in cast("list[object]", data["labels"])
                ]
                return issue
            if method != "POST" or data is None:
                raise AssertionError((method, path))
            calls.append("comment")
            if "labels" in calls and fail_at == "final-comment":
                raise failure("simulated final comment failure")
            comments.append({"body": str(data["body"])})
            return {}

        selected = self.session("Same", "new-native")
        arguments = parser().parse_args(
            ["claim", "401"]
            if operation == "claim"
            else [
                "update",
                "401",
                "Backfill native owner",
                "--owner",
                "New",
                "--owner-session",
                "new-native",
                "--owner-harness",
                "codex",
            ]
        )
        with (
            mock.patch.object(ledger, "find_session", return_value=selected),
            mock.patch.object(ledger, "verified_owner", return_value=selected),
            mock.patch.object(ledger, "item_history", return_value=issue),
            mock.patch.object(ledger, "api", side_effect=exchange),
            self.assertRaisesRegex(failure, "simulated"),
        ):
            if operation == "claim":
                ledger.claim(arguments)
            else:
                ledger.update(arguments)
        self.assertEqual(calls[:2], ["comment", "labels"])
        found = entry(issue)
        self.assertEqual(found["owner_state"], "unresolved")
        self.assertIsNone(found["owner_session"])
        self.assertFalse(
            ledger.mine(found, self.session(str(found["owner"]), "old-native"), {})
        )


class Sources(unittest.TestCase):
    def test_a_source_is_somewhere_a_reader_can_look(self) -> None:
        for source in (
            "https://github.com/poudyb/arias-playground-app",
            "card:memlab-try",
            "tylerlaprade/Fondly#48",
            "#182",
            "air:~/Code/xmas-heap-remix",
            __file__,
            "`git log -1`",
        ):
            self.assertTrue(checkable(source), source)

    def test_a_statement_about_the_world_is_no_source(self) -> None:
        for source in (
            "Tyler will look later",
            "~/no/such/folder",
            "`no-such-command-here --status`",
            "``",
            "card:",
        ):
            self.assertFalse(checkable(source), source)


class Format(unittest.TestCase):
    def test_titles_and_reasons_are_one_short_line(self) -> None:
        self.assertEqual(one_line("  Done in abc1234 ", "reason"), "Done in abc1234")
        for text in ("", "two\nlines", "x" * 121):
            with self.assertRaises(SystemExit):
                one_line(text, "reason")

    def test_update_changes_status_only_when_asked(self) -> None:
        cases: tuple[tuple[list[str], bool | None], ...] = (
            ([], None),
            (["--waiting"], True),
            (["--working"], False),
        )
        for flags, waiting in cases:
            args = parser().parse_args(
                ["update", "3", "note", *flags], namespace=UpdateArgs()
            )
            self.assertIs(args.waiting, waiting)

    def test_feedback_needs_evidence(self) -> None:
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parser().parse_args(["feedback", "gh-background times out"])


class Filing(unittest.TestCase):
    home: Path
    gh_calls: Path
    offline: Path
    issues: Path
    viewed: Path
    payloads: Path
    environ: dict[str, str]

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        bin_folder = self.home / "bin"
        bin_folder.mkdir()
        self.gh_calls = self.home / "gh-calls"
        self.offline = self.home / "offline"
        self.issues = self.home / "issues.json"
        self.viewed = self.home / "issue.json"
        self.payloads = self.home / "payloads"
        fake_gh = bin_folder / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            f'echo "$@" >>{self.gh_calls}\n'
            f'case " $* " in *" --input - "*) cat >>{self.payloads}; echo >>{self.payloads} ;; esac\n'
            f'if [ -e {self.offline} ]; then echo "gh: Forbidden (HTTP 403)" >&2; exit 1; fi\n'
            f"if [ -e {self.home / 'stalled'} ]; then exec sleep 30; fi\n"
            f"if [ -e {self.home / 'no-network'} ]; then printf 'error connecting to api.github.com\\ncheck your internet connection or https://githubstatus.com\\n' >&2; exit 1; fi\n"
            f'if [ -e {self.home / "rejected"} ]; then echo \'{{"message": "Validation Failed", "errors": [{{"resource": "Label", "code": "already_exists"}}]}}\'; echo "gh: Validation Failed (HTTP 422)" >&2; exit 1; fi\n'
            f'if [ "$2" = "--paginate" ]; then if [ -f {self.home / "receipt"} ]; then cat {self.home / "receipt"}; fi; exit 0; fi\n'
            f'if [ -e {self.home / "lost-response"} ]; then echo "unexpected EOF" >&2; exit 1; fi\n'
            f'if [ -e {self.home / "bad-response"} ]; then echo "{{"; exit 0; fi\n'
            'case "$1" in api) echo \'{"html_url": "https://example.com/1"}\' ;;\n'
            f'issue) if [ "$2" = view ]; then cat {self.viewed}; elif [ -e {self.issues} ]; then cat {self.issues}; else echo "[]"; fi ;; *) echo "[]" ;; esac\n'
        )
        fake_gh.chmod(0o755)
        self.environ = {
            **{
                key: value
                for key, value in os.environ.items()
                if key
                not in {
                    "CI",
                    "CODEX_THREAD_ID",
                    "CLAUDE_PID",
                    "GROK_SESSION_ID",
                    "ANTIGRAVITY_CONVERSATION_ID",
                    "OPENCODE_PID",
                    "OPENCODE_SESSION_ID",
                    "MUSE_SESSION_ID",
                }
            },
            "HOME": str(self.home),
            "PATH": f"{bin_folder}:{os.environ['PATH']}",
        }

    def ledger(
        self, *arguments: str, ci: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(LEDGER), *arguments],
            env={**self.environ, "CI": "true"} if ci else self.environ,
            capture_output=True,
            text=True,
            check=False,
        )

    def report(
        self,
        summary: str = "Default apps wait",
        *,
        evidence: str = "http opens with Safari",
        ci: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        return self.ledger(
            "feedback",
            "--as",
            "settings sync",
            "--project",
            "dotfiles",
            "--fit-summary",
            "--evidence",
            evidence,
            summary,
            ci=ci,
        )

    def test_feedback_from_a_ci_run_is_printed_instead_of_filed(self) -> None:
        result = self.report(ci=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "It would have filed: Default apps wait\nhttp opens with Safari",
            result.stderr,
        )
        self.assertNotEqual(self.ledger("retry-feedback", ci=True).returncode, 0)
        self.assertFalse(self.gh_calls.exists())

    def test_a_long_summary_is_cut_to_fit_and_kept_whole_in_the_evidence(
        self,
    ) -> None:
        summary = "word " * 40
        result = self.report(summary, ci=True)
        whole = " ".join(summary.split())
        self.assertIn(
            f"It would have filed: {whole[:119]}…\n{whole}\n\nhttp opens with Safari",
            result.stderr,
        )

    def test_a_script_closes_with_a_reason_of_any_length(self) -> None:
        reason = "Tyler answered " * 20
        refused = self.ledger("close", "--as", "ask check", "5", reason)
        self.assertNotEqual(refused.returncode, 0)
        closed = self.ledger("close", "--as", "ask check", "--fit-reason", "5", reason)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertIn("issues/5", self.gh_calls.read_text())

    def test_a_failed_filing_leaves_a_note_that_list_shows_until_it_files(
        self,
    ) -> None:
        self.offline.touch()
        self.assertNotEqual(self.report().returncode, 0)
        self.offline.unlink()
        listed = self.ledger("list")
        self.assertIn(
            "Not filed from this Mac: settings sync's feedback at ", listed.stderr
        )
        self.assertIn(
            ": Default apps wait\n    agent-ledger: gh api -X POST failed: gh: Forbidden (HTTP 403)",
            listed.stderr,
        )
        self.assertEqual(self.report().returncode, 0)
        self.assertNotIn("Not filed", self.ledger("list").stderr)

    def test_independent_pending_entries_retain_evidence_and_retry(self) -> None:
        self.offline.touch()
        self.assertNotEqual(self.report(evidence="first\nfull evidence").returncode, 0)
        self.assertNotEqual(self.report(evidence="second evidence").returncode, 0)
        self.offline.unlink()
        self.assertEqual(self.report("An independent success").returncode, 0)
        self.assertEqual(self.ledger("list").stderr.count("Not filed from this Mac"), 2)
        recovered = self.ledger("retry-feedback")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(recovered.stdout.splitlines(), ["https://example.com/1"] * 2)
        self.assertNotIn("Not filed", self.ledger("list").stderr)
        self.assertEqual(self.payloads.read_text().count(r"first\nfull evidence"), 2)
        self.assertEqual(self.payloads.read_text().count("second evidence"), 2)

    def test_an_ambiguous_create_is_sent_again_once_no_receipt_can_still_appear(
        self,
    ) -> None:
        (self.home / "lost-response").touch()
        self.assertNotEqual(self.report().returncode, 0)
        [path] = (self.home / ".local/state/agent-ledger/unfiled/submissions").glob(
            "*.json"
        )
        submission = cast("dict[str, object]", decode(path.read_text()))
        submission["tried"] = "2026-12-14T00:00:00+00:00"
        _ = path.write_text(json.dumps(submission))
        self.assertNotEqual(self.ledger("retry-feedback").returncode, 0)
        self.assertEqual(len(self.payloads.read_text().splitlines()), 2)

        (self.home / "lost-response").unlink()
        early = self.ledger("retry-feedback")
        self.assertIn("no receipt is visible", early.stderr)
        self.assertEqual(len(self.payloads.read_text().splitlines()), 2)

        submission["uncertain"] = True
        _ = path.write_text(json.dumps(submission))
        filed = self.ledger("retry-feedback")
        self.assertEqual(filed.returncode, 0, filed.stderr)
        self.assertEqual(filed.stdout.strip(), "https://example.com/1")
        self.assertFalse(path.exists())

    def test_an_ambiguous_create_is_not_sent_again_while_its_receipt_may_still_appear(
        self,
    ) -> None:
        (self.home / "lost-response").touch()
        self.assertNotEqual(self.report().returncode, 0)
        first_payload = self.payloads.read_text()
        missing = self.ledger("retry-feedback")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("no receipt is visible", missing.stderr)
        self.assertEqual(self.payloads.read_text(), first_payload)

        self.offline.touch()
        unavailable = self.ledger("retry-feedback")
        self.assertNotEqual(unavailable.returncode, 0)
        self.assertIn("403", unavailable.stderr)
        self.offline.unlink()
        (self.home / "receipt").write_text("https://example.com/42\n")
        reconciled = self.report()
        self.assertEqual(reconciled.returncode, 0, reconciled.stderr)
        self.assertEqual(reconciled.stdout.strip(), "https://example.com/42")
        self.assertEqual(self.payloads.read_text(), first_payload)
        self.assertNotIn("Not filed", self.ledger("list").stderr)
        marker = cast("dict[str, str]", decode(first_payload))["body"].splitlines()[-1]
        self.assertIn(marker, self.gh_calls.read_text())
        self.assertIn("state=all&per_page=100", self.gh_calls.read_text())

    def test_malformed_create_response_is_also_ambiguous(self) -> None:
        (self.home / "bad-response").touch()
        self.assertNotEqual(self.report().returncode, 0)
        missing = self.ledger("retry-feedback")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("no receipt is visible", missing.stderr)
        self.assertEqual(len(self.payloads.read_text().splitlines()), 1)

    def test_uncertain_report_does_not_block_other_retries(self) -> None:
        (self.home / "lost-response").touch()
        self.assertNotEqual(self.report("Uncertain").returncode, 0)
        (self.home / "lost-response").unlink()
        self.offline.touch()
        self.assertNotEqual(self.report("Rejected").returncode, 0)
        self.offline.unlink()

        retried = self.ledger("retry-feedback")
        self.assertEqual(retried.returncode, 1)
        self.assertEqual(retried.stdout.strip(), "https://example.com/1")
        self.assertIn("no receipt is visible", retried.stderr)
        listed = self.ledger("list")
        self.assertIn(": Uncertain", listed.stderr)
        self.assertNotIn(": Rejected", listed.stderr)

    def test_a_report_made_with_no_network_files_once_it_is_back(self) -> None:
        (self.home / "no-network").touch()
        self.assertNotEqual(self.report().returncode, 0)
        waiting = self.ledger("retry-feedback")
        self.assertIn("error connecting to api.github.com", waiting.stderr)
        (self.home / "no-network").unlink()
        filed = self.ledger("retry-feedback")
        self.assertEqual(filed.returncode, 0, filed.stderr)
        self.assertEqual(filed.stdout.strip(), "https://example.com/1")

    def test_a_stalled_create_stops_and_stays_uncertain(self) -> None:
        (self.home / "stalled").touch()
        path = self.home / "submission.json"
        submission: dict[str, object] = {
            "reporter": "settings sync",
            "created": "2026-12-14T00:00:00+00:00",
            "payload": {"title": "Default apps wait", "body": "", "labels": []},
            "uncertain": False,
            "error": "",
        }
        failure = cast(
            "type[Exception]", vars(cast("ModuleType", ledger))["LedgerError"]
        )
        with (
            mock.patch.object(ledger, "GH_TIMEOUT_SECONDS", 0.5),
            mock.patch.dict(os.environ, {"PATH": self.environ["PATH"]}),
            self.assertRaisesRegex(failure, "no reply from GitHub in 0.5 s"),
        ):
            ledger.deliver_submission(path, submission)
        saved = cast("dict[str, object]", decode(path.read_text()))
        self.assertTrue(saved["uncertain"])

    def test_legacy_note_is_visible_after_a_new_submission_succeeds(self) -> None:
        folder = self.home / ".local/state/agent-ledger/unfiled"
        folder.mkdir(parents=True)
        (folder / "settings sync").write_text("Date\nOld title\nOld error\n")
        self.assertEqual(self.report().returncode, 0)
        self.assertIn("Old title\n    Old error", self.ledger("list").stderr)

    def test_a_request_github_rejects_shows_githubs_reason(self) -> None:
        (self.home / "rejected").touch()
        rejected = self.ledger("claim", "--as", "ask check", "5")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Validation Failed (HTTP 422)", rejected.stderr)
        self.assertIn('"code": "already_exists"', rejected.stderr)

    def test_holds_finds_a_session_id_in_any_open_issues_notes(self) -> None:
        held = "88ebf273-c69d-4303-bb41-68340784b6b0"
        _ = self.issues.write_text(
            json.dumps(
                [
                    {
                        "number": 7,
                        "title": "Matatirtha waits on Tyler",
                        "body": "",
                        "comments": [
                            {"body": "Waits on card matatirtha-special-days."},
                            {"body": f"Reopen with --resume {held}."},
                        ],
                    },
                    {
                        "number": 8,
                        "title": "Other work",
                        "body": "no id",
                        "comments": [],
                    },
                ]
            )
        )
        found = self.ledger("holds", held)
        self.assertEqual((found.returncode, found.stdout), (0, "#7\n"))
        missing = self.ledger("holds", "00000000-1111")
        self.assertEqual((missing.returncode, missing.stdout), (1, ""))
        self.assertIn(
            "issue list --repo tylerlaprade/agents --state open",
            self.gh_calls.read_text(),
        )

    def test_holds_since_counts_only_what_a_later_note_says(self) -> None:
        held = "88ebf273-c69d-4303-bb41-68340784b6b0"
        marker = f'<!-- agent-owner {{"kind": "author", "id": "{held}"}} -->'
        notes = {
            "too early": ("2026-12-04T15:00:00Z", f"Reopen with --resume {held}."),
            "only signed": (
                "2026-12-04T17:00:00Z",
                f"From Sample, Claude Code session {held}, in /x.\n\n{marker}",
            ),
            "says it": ("2026-12-04T17:00:00Z", f"Reopen with --resume {held}."),
        }
        for case, (written, note) in notes.items():
            with self.subTest(case=case):
                _ = self.issues.write_text(
                    json.dumps(
                        [
                            {
                                "number": 7,
                                "title": "The courtyard",
                                "body": "",
                                "createdAt": "2026-12-01T00:00:00Z",
                                "comments": [{"body": note, "createdAt": written}],
                            }
                        ]
                    )
                )
                found = self.ledger("holds", held, "--since", "2026-12-04T16:00:00Z")
                self.assertEqual(found.returncode, 0 if case == "says it" else 1)

    def test_new_work_and_a_wait_are_refused_without_a_source_to_check(
        self,
    ) -> None:
        refused = self.ledger("claim", "--as", "Hex", "--project", "hex", "Fix the mic")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("new work needs --check WHERE", refused.stderr)
        vague = self.ledger(
            "update", "--as", "Hex", "--waiting", "--check", "Tyler knows", "5", "Waits"
        )
        self.assertNotEqual(vague.returncode, 0)
        self.assertIn("nobody can check Tyler knows", vague.stderr)
        self.assertFalse(self.payloads.exists())

        claimed = self.ledger(
            "claim",
            "--as",
            "Hex",
            "--project",
            "hex",
            "--check",
            "card:hex-labs",
            "Fix the mic",
        )
        self.assertEqual(claimed.returncode, 0, claimed.stderr)
        waited = self.ledger(
            "update",
            "--as",
            "Hex",
            "--waiting",
            "--check",
            "#182",
            "5",
            "Waits on #182",
        )
        self.assertEqual(waited.returncode, 0, waited.stderr)
        noted = self.ledger("update", "--as", "Hex", "5", "Built the first half")
        self.assertEqual(noted.returncode, 0, noted.stderr)
        bodies = [
            str(cast("dict[str, object]", decode(line))["body"])
            for line in self.payloads.read_text().splitlines()
            if '"body"' in line
        ]
        self.assertTrue(bodies[0].startswith("Check: card:hex-labs\n\nFrom Hex"))
        self.assertEqual(bodies[1], "Check: #182\n\nWaits on #182\n\n— Hex")
        self.assertEqual(bodies[2], "Built the first half\n\n— Hex")

    def test_a_check_into_one_commits_snapshot_is_written_through_current(
        self,
    ) -> None:
        self.install_check_rules()
        snapshots = self.home / ".local/share/agents"
        for folder in ("a" * 40, "current"):
            program = snapshots / folder / "bossman/bin/last-messages"
            program.parent.mkdir(parents=True)
            program.touch()
        tool = "bossman/bin/last-messages Queen"
        cases = {
            f"`{snapshots}/{'a' * 40}/{tool}`": f"`{snapshots}/current/{tool}`",
            f"air:~/.local/share/dotfiles/{'b' * 40}/Brewfile": (
                "air:~/.local/share/dotfiles/current/Brewfile"
            ),
        }
        for number, (named, written) in enumerate(cases.items()):
            waited = self.ledger(
                "update", "--as", "Hex", "--waiting", "--check", named, "5", "Waits"
            )
            self.assertEqual(waited.returncode, 0, waited.stderr)
            bodies = [
                str(cast("dict[str, object]", decode(line))["body"])
                for line in self.payloads.read_text().splitlines()
                if '"body"' in line
            ]
            self.assertEqual(bodies[number], f"Check: {written}\n\nWaits\n\n— Hex")

    def install_check_rules(self) -> None:
        rules = self.home / ".local/share/agents/current/lib/ledger_checks.py"
        rules.parent.mkdir(parents=True, exist_ok=True)
        rules.write_text(
            "def refusal(command):\n"
            "    return 'costs a model prompt' if command.startswith('agy') else None\n"
        )

    def test_a_command_check_the_scan_would_refuse_is_never_written(self) -> None:
        self.install_check_rules()
        (self.home / "bin" / "agy").write_text("#!/bin/sh\n")
        (self.home / "bin" / "agy").chmod(0o755)
        for arguments in (
            ("update", "--as", "Hex", "--waiting", "--check", "`agy -p hi`", "5", "W"),
            ("claim", "--as", "Hex", "--check", "`agy -p hi`", "Watch the quota"),
        ):
            with self.subTest(arguments=arguments):
                refused = self.ledger(*arguments)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(
                    "--check `agy -p hi` can't stand: costs a model prompt.",
                    refused.stderr,
                )
        self.assertFalse(self.payloads.exists())

    def test_a_command_check_needs_the_agents_tools(self) -> None:
        refused = self.ledger(
            "update", "--as", "Hex", "--waiting", "--check", "`true`", "5", "Waits"
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("required ledger check component is missing", refused.stderr)
        self.assertFalse(self.payloads.exists())

    def test_an_item_that_only_tracks_tyler_s_answer_says_it_is_not_delivered(
        self,
    ) -> None:
        said = "the item is tracked, not delivered"
        for checks, hinted in (
            (("card:hex-labs",), True),
            (("#182",), False),
            (("card:hex-labs", "#182"), False),
        ):
            sources = [word for check in checks for word in ("--check", check)]
            waits = self.ledger(
                "update", "--as", "Hex", "--waiting", *sources, "5", "His pick"
            )
            self.assertEqual(waits.returncode, 0, waits.stderr)
            self.assertEqual(said in waits.stderr, hinted, waits.stderr)

    def test_a_note_that_may_report_what_a_check_saw_is_added_with_a_hint(self) -> None:
        for note in (
            "Rechecked Dec 11: the upstream PR is still open",
            "Re-checked: card still open",
            "Muse bridge was offline at 04:20 Dec 12",
            "it was down at 4:20",
            "Still unanswered as of this morning",
            "Not rechecked yet: the fix landed in 1a2b3c4",
        ):
            added = self.ledger("update", "--as", "Hex", "5", note)
            self.assertEqual(added.returncode, 0, f"{note}: {added.stderr}")
            self.assertIn(
                "may read as what a check saw, which a later reader would take as live. To "
                "record a recheck with nothing changed, run `agent-ledger checked 5`",
                added.stderr,
            )
            self.assertIn(note, self.payloads.read_text())
        for note in (
            "Waits on Tyler's pick in #182",
            "Waits on the 15:30 UTC watch",
            "about 12:00 UTC Dec 13 at the earliest",
        ):
            waits = self.ledger(
                "update", "--as", "Hex", "--waiting", "--check", "#182", "5", note
            )
            self.assertEqual(waits.returncode, 0, f"{note}: {waits.stderr}")
            self.assertNotIn("may read as what a check saw", waits.stderr)

    def test_a_check_that_names_the_item_itself_is_refused(self) -> None:
        for source in (
            "#5",
            "tylerlaprade/agents#5",
            "https://github.com/tylerlaprade/agents/issues/5",
        ):
            for arguments in (
                ("update", "--as", "Hex", "--waiting", "--check", source, "5", "Waits"),
                ("claim", "--as", "Hex", "--check", source, "5"),
            ):
                refused = self.ledger(*arguments)
                self.assertNotEqual(refused.returncode, 0, arguments)
                self.assertIn(
                    f"--check {source} names #5 itself. A check names where the item's "
                    "state lives, never this item",
                    refused.stderr,
                )
        self.assertFalse(self.gh_calls.exists())
        other = self.ledger(
            "update", "--as", "Hex", "--waiting", "--check", "#50", "5", "Waits on #50"
        )
        self.assertEqual(other.returncode, 0, other.stderr)

    def test_a_new_owner_inherits_the_latest_check_that_names_somewhere_else(
        self,
    ) -> None:
        _ = self.viewed.write_text(
            json.dumps(
                {
                    "number": 5,
                    "body": "Check: card:hex-labs\n\nFrom Hex",
                    "comments": [
                        {"body": "Check: #182\n\nWaits on #182\n\n— Hex"},
                        {
                            "body": "Check: https://github.com/tylerlaprade/agents/issues/5"
                            "\n\nReassigned\n\n— sweep"
                        },
                    ],
                }
            )
        )
        moved = self.ledger(
            "update",
            "--as",
            "Hex",
            "--owner",
            "Flint",
            "--waiting",
            "5",
            "Waits on Flint",
        )
        self.assertEqual(moved.returncode, 0, moved.stderr)
        bodies = [
            str(cast("dict[str, object]", decode(line))["body"])
            for line in self.payloads.read_text().splitlines()
            if '"body"' in line
        ]
        self.assertIn("Check: #182\n\nWaits on Flint\n\n— Hex", bodies)

    def test_only_the_owner_records_a_check_and_list_shows_it(self) -> None:
        issue: dict[str, object] = {
            "number": 5,
            "title": "Fix the mic",
            "body": "Check: #182",
            "labels": [{"name": "owner:Hex"}, {"name": "waiting"}],
            "updatedAt": "2026-11-28T12:00:00Z",
            "comments": [],
            "url": "https://github.com/tylerlaprade/agents/issues/5",
        }
        _ = self.viewed.write_text(json.dumps(issue))
        _ = self.issues.write_text(json.dumps([issue]))
        refused = self.ledger("checked", "--as", "Flint", "5")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("#5 belongs to Hex", refused.stderr)
        recorded = self.ledger("checked", "--as", "Hex", "5")
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertFalse(self.payloads.exists())
        self.assertEqual(
            [call.split()[:2] for call in self.gh_calls.read_text().splitlines()],
            [["issue", "view"], ["issue", "view"]],
        )
        times = cast(
            "dict[str, str]",
            decode((self.home / ".local/state/agent-ledger/checked.json").read_text()),
        )
        self.assertEqual(list(times), ["5"])
        listed = cast(
            "list[dict[str, object]]", decode(self.ledger("list", "--json").stdout)
        )
        self.assertEqual(listed[0]["checked"], times["5"])
        stale = self.ledger("list", "--json", "--stale", "1")
        self.assertEqual(decode(stale.stdout), [])


if __name__ == "__main__":
    unittest.main()
