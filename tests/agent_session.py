from __future__ import annotations

import ctypes
import errno
import io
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
    hook_harness,
    main,
    program_of,
    unreadable_hook_diagnostic,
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
    def test_identity_mark_inventory_is_metadata_without_an_actor_or_kernel_walk(
        self,
    ) -> None:
        output = io.StringIO()
        with (
            mock.patch("sys.argv", ["agent_session.py", "--identity-marks"]),
            mock.patch("sys.stdout", output),
            mock.patch(
                "scripts.agent_session.ancestors",
                side_effect=AssertionError("No actor query is needed"),
            ),
        ):
            self.assertEqual(main(), 0)
        markers = cast("dict[str, object]", json.loads(output.getvalue()))
        self.assertEqual(markers["opencode"], "OPENCODE_SESSION_ID")
        self.assertIsNone(markers["antigravity"])
        self.assertNotIn("ANTIGRAVITY_CONVERSATION_ID", markers.values())

    def test_hook_harness_uses_nearest_native_executable_without_inherited_session_marks(
        self,
    ) -> None:
        seen = lineage(
            Ancestor(10, frozenset({"CODEX_THREAD_ID"})), Ancestor(20, frozenset())
        )
        paths = {
            10: str(Path.home() / ".grok/downloads/grok-1.0.106-macos-aarch64"),
            20: "/native/codex",
        }
        with mock.patch("scripts.agent_session.program_of", side_effect=paths.get):
            self.assertEqual(hook_harness(seen), "grok")

    def test_unreadable_hook_emitter_never_defaults_to_an_agent_family(self) -> None:
        with (
            mock.patch("scripts.agent_session.program_of", return_value=None),
            self.assertRaisesRegex(SessionError, "unreadable"),
        ):
            _ = hook_harness(lineage(Ancestor(10, frozenset({"CODEX_THREAD_ID"}))))

    def test_a_binary_removed_by_an_update_is_named_by_its_saved_exec_path(
        self,
    ) -> None:
        def removed(_pid: int, _address: object, _size: int) -> int:
            ctypes.set_errno(errno.ENOENT)
            return 0

        with (
            mock.patch("scripts.agent_session.proc_pidpath", side_effect=removed),
            mock.patch(
                "scripts.agent_session.launch_arguments",
                return_value=("/Users/tyler/.local/bin/claude", b""),
            ),
        ):
            self.assertEqual(program_of(10), "/Users/tyler/.local/bin/claude")

    def test_only_a_missing_binary_falls_back_to_the_saved_exec_path(self) -> None:
        def denied(_pid: int, _address: object, _size: int) -> int:
            ctypes.set_errno(errno.EACCES)
            return 0

        with (
            mock.patch("scripts.agent_session.proc_pidpath", side_effect=denied),
            mock.patch(
                "scripts.agent_session.launch_arguments",
                side_effect=AssertionError("No fallback for a refused path"),
            ),
        ):
            self.assertIsNone(program_of(10))

    def test_unreadable_hook_diagnostic_keeps_pid_errno_and_never_queries_farther_authority(
        self,
    ) -> None:
        queried: list[int] = []

        def missing_path(pid: int, _address: object, _size: int) -> int:
            queried.append(pid)
            self.assertEqual(ctypes.get_errno(), 0)
            ctypes.set_errno(errno.EACCES)
            return 0

        def diagnostic(pid: int, path_errno: int) -> dict[str, object]:
            ctypes.set_errno(errno.ENOENT)
            return unreadable_hook_diagnostic(pid, path_errno)

        def one_unreadable() -> Iterator[Ancestor]:
            yield Ancestor(10, frozenset({"CLAUDE_PID"}))
            self.fail("An unreadable image never permits a farther authority query")

        with (
            mock.patch("scripts.agent_session.proc_pidpath", side_effect=missing_path),
            mock.patch(
                "scripts.agent_session.proc_pidinfo",
                side_effect=AssertionError("No metadata query after path refusal"),
            ),
            mock.patch(
                "scripts.agent_session.unreadable_hook_diagnostic",
                side_effect=diagnostic,
            ),
            self.assertRaisesRegex(SessionError, "unreadable") as raised,
        ):
            _ = hook_harness(one_unreadable)
        observed = cast(
            "dict[str, object]",
            json.loads(str(raised.exception).split("diagnostic=", 1)[1]),
        )
        self.assertEqual(observed["pid"], 10)
        self.assertEqual(observed["procPidpathErrno"], errno.EACCES)
        self.assertEqual(queried, [10])

    def test_unreadable_helper_cli_keeps_stdout_empty_exit_one_and_existing_stderr_channel(
        self,
    ) -> None:
        output = io.StringIO()
        errors = io.StringIO()
        diagnostic = {"pid": 10, "procPidpathErrno": errno.EPERM}
        ctypes.set_errno(errno.EPERM)
        with (
            mock.patch("scripts.agent_session.program_of", return_value=None),
            mock.patch(
                "scripts.agent_session.unreadable_hook_diagnostic",
                return_value=diagnostic,
            ) as observed,
            mock.patch(
                "scripts.agent_session.hook_harness",
                side_effect=lambda: hook_harness(lineage(Ancestor(10, None))),
            ),
            mock.patch("sys.argv", ["agent_session.py", "--hook-harness"]),
            mock.patch("sys.stdout", output),
            mock.patch("sys.stderr", errors),
        ):
            self.assertEqual(main(), 1)
        observed.assert_called_once_with(10, errno.EPERM)
        self.assertEqual(output.getvalue(), "")
        self.assertTrue(
            errors.getvalue().startswith(
                "agent identity: The native hook emitter's executable is unreadable; diagnostic="
            )
        )
        self.assertEqual(
            cast("object", json.loads(errors.getvalue().split("diagnostic=", 1)[1])),
            diagnostic,
        )

    def test_readable_hook_uses_no_diagnostic_queries_or_success_logging(self) -> None:
        output = io.StringIO()
        errors = io.StringIO()
        with (
            mock.patch(
                "scripts.agent_session.program_of", return_value="/native/claude"
            ),
            mock.patch(
                "scripts.agent_session.unreadable_hook_diagnostic",
                side_effect=AssertionError("No diagnostic on a readable image"),
            ),
            mock.patch(
                "scripts.agent_session.hook_harness",
                side_effect=lambda: hook_harness(lineage(Ancestor(10, None))),
            ),
            mock.patch("sys.argv", ["agent_session.py", "--hook-harness"]),
            mock.patch("sys.stdout", output),
            mock.patch("sys.stderr", errors),
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(output.getvalue(), "claude\n")
        self.assertEqual(errors.getvalue(), "")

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
            lineage(),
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
        class NoNativeRecords:
            def recovery_process(
                self, _tool: str, _pid: int
            ) -> dict[str, object] | None:
                return None

        provider = self.folder / "agents-lib"
        provider.mkdir()
        _ = (provider / "runtime_sessions.py").write_text("")
        with (
            mock.patch(
                "scripts.agent_session.program_of",
                return_value="/Applications/Antigravity/agy",
            ),
            mock.patch("scripts.agent_session.AGENTS_LIB", provider),
            mock.patch(
                "scripts.agent_session.importlib.import_module",
                return_value=NoNativeRecords(),
            ),
            self.assertRaisesRegex(SessionError, "not a human caller"),
        ):
            current_session({}, lineage(Ancestor(42, frozenset())))

    def test_missing_native_process_provider_fails_clearly_instead_of_returning_human(
        self,
    ) -> None:
        with (
            mock.patch(
                "scripts.agent_session.program_of",
                return_value="/Applications/Antigravity/agy",
            ),
            mock.patch(
                "scripts.agent_session.AGENTS_LIB", self.folder / "not-installed"
            ),
            self.assertRaisesRegex(
                SessionError, "required native process identity provider is missing"
            ),
        ):
            current_session({}, lineage(Ancestor(42, frozenset())))

    def test_nearest_unmarked_antigravity_beats_an_inherited_codex_parent(self) -> None:
        actor = Session(
            "Antigravity", "native-conversation", "AGY worker", "/workspace"
        )
        with (
            mock.patch(
                "scripts.agent_session.program_of",
                return_value="/Applications/Antigravity/agy",
            ),
            mock.patch("scripts.agent_session.recovered_process", return_value=actor),
        ):
            found = current_session(
                {"CODEX_THREAD_ID": CODEX_THREAD},
                lineage(Ancestor(42, frozenset({"CODEX_THREAD_ID"}))),
                self.claude_sessions,
                self.codex_threads,
                self.opencode_db,
            )
        self.assertIsNotNone(found)
        if found is None:
            self.fail("Native process record should resolve")
        self.assertEqual(found.id, "native-conversation")
        self.assertEqual(found.harness, "Antigravity")
        self.assertEqual(cast("Session", found.started_by).id, CODEX_THREAD)

    def test_versioned_native_grok_without_marker_is_never_a_human_caller(self) -> None:
        executable = str(Path.home() / ".grok/downloads/grok-1.0.106-macos-aarch64")
        with (
            mock.patch("scripts.agent_session.program_of", return_value=executable),
            mock.patch(
                "scripts.agent_session.recovered_process",
                side_effect=SessionError("native ambiguity; not a human caller"),
            ),
            self.assertRaisesRegex(SessionError, "not a human"),
        ):
            current_session({}, lineage(Ancestor(16116, frozenset())))

    def test_opencode2_title_uses_own_native_session_table(self) -> None:
        with closing(sqlite3.connect(self.opencode_db)) as db, db:
            db.execute("CREATE TABLE session_v2(id TEXT PRIMARY KEY,title TEXT)")
            db.execute("INSERT INTO session_v2 VALUES('ses-v2','Native v2 title')")
        self.assertEqual(
            self.session({"OPENCODE_SESSION_ID": "ses-v2"}),
            Session("OpenCode", "ses-v2", "Native v2 title", str(Path.cwd())),
        )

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

    def test_unverified_opencode_pid_alias_does_not_create_native_identity(
        self,
    ) -> None:
        self.assertIsNone(self.session({"OPENCODE_PID": "8100"}))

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
