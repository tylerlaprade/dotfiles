from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, cast, final, override
from unittest import mock

from scripts.agent_session import (
    Ancestor,
    Harness,
    Session,
    SessionError,
    current_session,
    harness_chain,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

CLAUDE_PID = "4100"
CODEX_THREAD = "019a-codex-thread"


def lineage(*ancestors: Ancestor) -> Callable[[], Iterator[Ancestor]]:
    return lambda: iter(ancestors)


def shell_with(*marks: str) -> Ancestor:
    return Ancestor(9000, frozenset(("HOME", "PATH", *marks)))


def no_lineage() -> Iterator[Ancestor]:
    raise AssertionError("a single mark needs no walk through the ancestors")


@final
class HarnessChainTest(unittest.TestCase):
    def test_no_mark_is_no_agent(self) -> None:
        self.assertEqual(harness_chain({"HOME": "/Users/tyler"}, no_lineage), [])

    def test_a_single_mark_names_its_harness_without_walking_the_ancestors(
        self,
    ) -> None:
        self.assertEqual(
            harness_chain({"CODEX_THREAD_ID": CODEX_THREAD}, no_lineage),
            [Harness.CODEX],
        )

    def test_codex_started_by_a_claude_session_made_the_commit(self) -> None:
        environ = {"CLAUDE_PID": CLAUDE_PID, "CODEX_THREAD_ID": CODEX_THREAD}
        codex = Ancestor(5000, frozenset(("CLAUDE_PID", "HOME")))
        claude = Ancestor(int(CLAUDE_PID), frozenset(("HOME",)))
        self.assertEqual(
            harness_chain(
                environ,
                lineage(shell_with("CLAUDE_PID", "CODEX_THREAD_ID"), codex, claude),
            ),
            [Harness.CODEX, Harness.CLAUDE],
        )

    def test_claude_started_by_a_codex_session_made_the_commit(self) -> None:
        environ = {"CLAUDE_PID": CLAUDE_PID, "CODEX_THREAD_ID": CODEX_THREAD}
        claude = Ancestor(int(CLAUDE_PID), frozenset(("CODEX_THREAD_ID", "HOME")))
        codex = Ancestor(5000, frozenset(("HOME",)))
        self.assertEqual(
            harness_chain(
                environ,
                lineage(shell_with("CLAUDE_PID", "CODEX_THREAD_ID"), claude, codex),
            ),
            [Harness.CLAUDE, Harness.CODEX],
        )

    def test_a_starter_that_is_no_ancestor_is_known_by_its_inherited_mark(self) -> None:
        environ = {"CLAUDE_PID": CLAUDE_PID, "CODEX_THREAD_ID": CODEX_THREAD}
        codex_daemon = Ancestor(5000, frozenset(("HOME",)))
        self.assertEqual(
            harness_chain(environ, lineage(codex_daemon)),
            [Harness.CODEX, Harness.CLAUDE],
        )

    def test_two_starters_that_are_no_ancestors_cannot_be_ordered(self) -> None:
        environ = {
            "CLAUDE_PID": CLAUDE_PID,
            "CODEX_THREAD_ID": CODEX_THREAD,
            "GROK_SESSION_ID": "grok-1",
        }
        codex_daemon = Ancestor(5000, frozenset(("HOME", "GROK_SESSION_ID")))
        self.assertEqual(harness_chain(environ, lineage(codex_daemon)), [Harness.CODEX])

    def test_an_unreadable_ancestor_places_no_mark_so_it_counts_as_inherited(
        self,
    ) -> None:
        environ = {"CLAUDE_PID": CLAUDE_PID, "GROK_SESSION_ID": "grok-1"}
        unreadable = Ancestor(6000, None)
        claude = Ancestor(int(CLAUDE_PID), None)
        self.assertEqual(
            harness_chain(environ, lineage(unreadable, claude)),
            [Harness.CLAUDE, Harness.GROK],
        )

    def test_two_marks_set_by_one_process_fail_loudly(self) -> None:
        environ = {"CODEX_THREAD_ID": CODEX_THREAD, "GROK_SESSION_ID": "grok-1"}
        with self.assertRaisesRegex(SessionError, "Codex, Grok at once"):
            harness_chain(environ, lineage(Ancestor(7000, frozenset(("HOME",)))))

    def test_marks_no_ancestor_set_fail_loudly(self) -> None:
        environ = {"CLAUDE_PID": CLAUDE_PID, "CODEX_THREAD_ID": CODEX_THREAD}
        with self.assertRaisesRegex(SessionError, "no ancestor set any of their marks"):
            harness_chain(environ, lineage(shell_with("CLAUDE_PID", "CODEX_THREAD_ID")))


@final
class CurrentSessionTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.claude_sessions = self.folder / "sessions"
        self.claude_sessions.mkdir()
        self.codex_threads = self.folder / "session_index.jsonl"
        self.opencode_db = self.folder / "opencode.db"

    def session(self, environ: Mapping[str, str]) -> Session | None:
        return current_session(
            environ,
            no_lineage if len(environ) > 0 else lineage(),
            self.claude_sessions,
            self.codex_threads,
            self.opencode_db,
        )

    def test_a_claude_session_is_read_from_its_record(self) -> None:
        record = {
            "sessionId": "b627",
            "name": "Commit forensics",
            "cwd": "/Users/tyler/Code/dotfiles",
        }
        (self.claude_sessions / f"{CLAUDE_PID}.json").write_text(json.dumps(record))
        self.assertEqual(
            self.session({"CLAUDE_PID": CLAUDE_PID}),
            Session(
                "Claude Code", "b627", "Commit forensics", "/Users/tyler/Code/dotfiles"
            ),
        )

    def test_an_unmarked_native_agent_never_becomes_a_human_caller(self) -> None:
        with (
            mock.patch(
                "scripts.agent_session.program_of",
                return_value="/Applications/Antigravity/agy",
            ),
            self.assertRaisesRegex(SessionError, "not a human caller"),
        ):
            current_session({}, lineage(Ancestor(42, frozenset())))

    def test_a_claude_session_without_a_record_has_no_name_and_works_in_this_folder(
        self,
    ) -> None:
        self.assertEqual(
            self.session({"CLAUDE_PID": CLAUDE_PID}),
            Session("Claude Code", "", "", str(Path.cwd())),
        )

    def test_a_codex_threads_latest_name_wins(self) -> None:
        rows = [
            {"id": CODEX_THREAD, "thread_name": "First name"},
            {"id": "other", "thread_name": "Someone else"},
            {"id": CODEX_THREAD, "thread_name": "Renamed"},
        ]
        self.codex_threads.write_text(
            "".join(json.dumps(row) + "\n" for row in rows) + "not json\n"
        )
        self.assertEqual(
            self.session({"CODEX_THREAD_ID": CODEX_THREAD}),
            Session("Codex", CODEX_THREAD, "Renamed", str(Path.cwd())),
        )

    def test_native_identity_names_in_process_threads_without_a_cli_index(self) -> None:
        cache = self.folder / "native.json"
        cache.write_text(
            json.dumps(
                {
                    "records": {
                        CODEX_THREAD: {
                            "sessionId": CODEX_THREAD,
                            "name": "In-process worker",
                        }
                    }
                }
            )
        )
        with mock.patch("scripts.agent_session.NATIVE_SESSIONS", cache):
            selected = self.session({"CODEX_THREAD_ID": CODEX_THREAD})
            self.assertIsNotNone(selected)
            self.assertEqual(selected.name, "In-process worker")
            cache.write_text(
                json.dumps(
                    {
                        "records": {
                            CODEX_THREAD: {
                                "sessionId": "parent-thread",
                                "name": "Wrong parent",
                            }
                        }
                    }
                )
            )
            self.assertEqual(
                cast("Session", self.session({"CODEX_THREAD_ID": CODEX_THREAD})).name,
                "",
            )

    def test_an_opencode_session_is_named_by_its_title(self) -> None:
        with closing(sqlite3.connect(self.opencode_db)) as connection, connection:
            connection.execute(
                "create table session (id text primary key, title text not null)"
            )
            connection.execute("insert into session values ('ses_1', 'Fix the build')")
        self.assertEqual(
            self.session({"OPENCODE_PID": "8100", "OPENCODE_SESSION_ID": "ses_1"}),
            Session("OpenCode", "ses_1", "Fix the build", str(Path.cwd())),
        )

    def test_an_opencode_session_without_its_plugin_has_no_id(self) -> None:
        self.assertEqual(
            self.session({"OPENCODE_PID": "8100"}),
            Session("OpenCode", "", "", str(Path.cwd())),
        )

    def test_a_session_started_inside_another_names_its_starter(self) -> None:
        record = {
            "sessionId": "b627",
            "name": "Commit forensics",
            "cwd": "/Users/tyler/Code/dotfiles",
        }
        (self.claude_sessions / f"{CLAUDE_PID}.json").write_text(json.dumps(record))
        environ = {"CLAUDE_PID": CLAUDE_PID, "CODEX_THREAD_ID": CODEX_THREAD}
        codex = Ancestor(5000, frozenset(("CLAUDE_PID", "HOME")))
        claude = Ancestor(int(CLAUDE_PID), frozenset(("HOME",)))
        session = current_session(
            environ,
            lineage(codex, claude),
            self.claude_sessions,
            self.codex_threads,
            self.opencode_db,
        )
        starter = Session(
            "Claude Code", "b627", "Commit forensics", "/Users/tyler/Code/dotfiles"
        )
        self.assertEqual(
            session, Session("Codex", CODEX_THREAD, "", str(Path.cwd()), starter)
        )

    def test_verified_grok_and_muse_markers_carry_their_ids(self) -> None:
        self.assertEqual(
            self.session({"GROK_SESSION_ID": "grok-1"}),
            Session("Grok", "grok-1", "", str(Path.cwd())),
        )
        self.assertEqual(
            self.session({"MUSE_SESSION_ID": "muse-1"}),
            Session("Muse Code", "muse-1", "", str(Path.cwd())),
        )

    def test_a_plausible_but_unverified_agy_variable_cannot_establish_identity(
        self,
    ) -> None:
        self.assertIsNone(
            current_session({"ANTIGRAVITY_CONVERSATION_ID": "unverified"}, lineage())
        )
        self.assertEqual(
            harness_chain({"ANTIGRAVITY_CONVERSATION_ID": "unverified"}, no_lineage), []
        )


if __name__ == "__main__":
    unittest.main()
