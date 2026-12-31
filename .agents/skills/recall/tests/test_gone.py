"""Sessions whose transcripts are gone: what the index holds for each is written out once, to its own file.

Claude Code deleted transcripts older than 30 days until mid-November, and for those the index is the only copy.
A rebuilt or lost index would take them with it, so each indexing pass saves any it finds and never touches a file
it saved before.
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from typing import override

import recall
from support import Corpus, claude_entry, connect, pointed_at


class GoneSessions(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    corpus: Corpus
    db: str
    gone: Path

    @override
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.corpus = Corpus(Path(self._tmp.name) / "corpus")
        self.db = str(Path(self._tmp.name) / "index.db")
        self.gone = self.corpus.root / "gone"

    def index(self, *, force: bool = False) -> recall.IndexRun:
        with pointed_at(self.corpus, self.db):
            conn = connect(self.db)
            try:
                return recall.index_sessions(conn, force=force)
            finally:
                conn.close()

    def saved(self) -> list[Path]:
        return sorted(self.gone.glob("*.md")) if self.gone.is_dir() else []

    def test_a_present_transcript_is_not_saved(self) -> None:
        self.corpus.claude_session(
            "10101010-1010-1010-1010-101010101010", [claude_entry("still on disk")]
        )
        self.assertEqual(self.index().saved_gone, 0)
        self.assertEqual(self.saved(), [])

    def test_a_gone_transcript_is_saved_with_its_id_date_project_and_messages_in_order(
        self,
    ) -> None:
        path = self.corpus.claude_session(
            "20202020-2020-2020-2020-202020202020",
            [
                claude_entry(
                    "first from Tyler",
                    cwd="/Users/tyler/Code/dotfiles",
                    ts="2026-06-03T10:00:00Z",
                ),
                claude_entry(
                    "the agent's answer",
                    role="assistant",
                    cwd="/Users/tyler/Code/dotfiles",
                ),
                claude_entry("second from Tyler", cwd="/Users/tyler/Code/dotfiles"),
            ],
        )
        self.index()
        path.unlink()
        self.assertEqual(self.index().saved_gone, 1)
        [saved] = self.saved()
        self.assertRegex(
            saved.name,
            r"^2026-06-0[23]_claude_dotfiles_20202020-2020-2020-2020-202020202020\.md$",
        )
        text = saved.read_text()
        self.assertIn("# Session 20202020-2020-2020-2020-202020202020\n", text)
        self.assertIn("- Project: /Users/tyler/Code/dotfiles\n", text)
        self.assertIn(f"- Transcript was: {path}\n", text)
        self.assertLess(
            text.index("first from Tyler"), text.index("the agent's answer")
        )
        self.assertLess(
            text.index("the agent's answer"), text.index("second from Tyler")
        )

    def test_a_saved_session_is_never_written_again(self) -> None:
        path = self.corpus.claude_session(
            "30303030-3030-3030-3030-303030303030", [claude_entry("keep me")]
        )
        self.index()
        path.unlink()
        self.index()
        [saved] = self.saved()
        saved.write_text("Tyler's own notes on this one\n")
        self.assertEqual(self.index(force=True).saved_gone, 0)
        self.assertEqual(saved.read_text(), "Tyler's own notes on this one\n")

    def test_a_saved_session_outlives_its_index(self) -> None:
        path = self.corpus.claude_session(
            "40404040-4040-4040-4040-404040404040", [claude_entry("only copy")]
        )
        self.index()
        path.unlink()
        self.index()
        Path(self.db).unlink()
        self.index()
        [saved] = self.saved()
        self.assertIn("only copy", saved.read_text())

    def test_saved_sessions_are_readable_only_by_their_owner(self) -> None:
        path = self.corpus.claude_session(
            "50505050-5050-5050-5050-505050505050", [claude_entry("private")]
        )
        self.index()
        path.unlink()
        self.index()
        [saved] = self.saved()
        self.assertEqual(stat.S_IMODE(self.gone.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

    def test_a_row_from_before_file_paths_were_stored_is_saved_as_gone(self) -> None:
        self.index()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO sessions (session_id, source, file_path, project, slug, timestamp) "
                "VALUES ('60606060', 'claude', '', '/Users/tyler/Code', '', 0)"
            )
            conn.execute(
                "INSERT INTO messages (session_id, role, text) VALUES ('60606060', 'user', 'pathless')"
            )
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.index().saved_gone, 1)
        [saved] = self.saved()
        self.assertEqual(saved.name, "undated_claude_Code_60606060.md")

    def forget(self, target: str, project: str | None = None) -> int:
        with (
            pointed_at(self.corpus, self.db),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            return recall.forget_here(target, None, project)

    def held(self) -> list[str]:
        conn = sqlite3.connect(self.db)
        try:
            rows = recall.fetch_all(conn, "SELECT text FROM messages ORDER BY text")
            return [recall.sql_text(text) for (text,) in rows]
        finally:
            conn.close()

    def test_a_forgotten_folder_loses_its_gone_sessions_and_stays_forgotten(
        self,
    ) -> None:
        for digit, cwd in (
            ("1", "/scratch/probe"),
            ("2", "/scratch/probe"),
            ("3", "/work"),
        ):
            path = self.corpus.claude_session(
                "-".join(digit * size for size in (8, 4, 4, 4, 12)),
                [claude_entry(f"line {digit}", cwd=cwd)],
            )
            self.index()
            path.unlink()
        self.index()
        self.assertEqual(self.forget("/scratch/probe"), 0)
        self.index(force=True)
        self.assertEqual(self.held(), ["line 3"])
        [saved] = self.saved()
        self.assertIn("line 3", saved.read_text())

    def test_a_session_still_on_disk_is_not_forgotten(self) -> None:
        session = "70707070-7070-7070-7070-707070707070"
        self.corpus.claude_session(session, [claude_entry("working history")])
        self.index()
        self.assertEqual(self.forget(session), recall.EXIT_NO_RESULTS)
        self.assertEqual(self.held(), ["working history"])

    def test_a_session_outside_the_named_project_is_not_forgotten(self) -> None:
        session = "80808080-8080-8080-8080-808080808080"
        path = self.corpus.claude_session(
            session, [claude_entry("working history", cwd="/work")]
        )
        self.index()
        path.unlink()
        self.assertEqual(self.forget(session, "/scratch"), 0)
        self.assertEqual(self.held(), ["working history"])


if __name__ == "__main__":
    unittest.main()
