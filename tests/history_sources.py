from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import final, override
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)

import recall
from manifest import MIRRORED_PATTERNS, OPENCODE_DB_RELATIVE

from scripts.sync.history_backup import sources


@final
class HistorySourcesTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "home"
        self.work = root / "work"
        self.work.mkdir()

    def file(self, name: str) -> Path:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_every_recall_source_is_covered(self) -> None:
        with patch.object(recall, "MIRROR_DIR", self.work / "absent"):
            live_roots = [
                self.home / path.relative_to(Path.home())
                for path in recall.session_roots()[0]
            ]
        mirror_roots = recall.mirrored_roots(self.home)
        database = self.home / OPENCODE_DB_RELATIVE
        for path in {*live_roots, *mirror_roots} - {database}:
            path.mkdir(parents=True, exist_ok=True)
        database.parent.mkdir(parents=True, exist_ok=True)
        transcripts = [
            self.file(
                str(directory / pattern).replace("**", "nested").replace("*", "session")
            )
            for directory, pattern in MIRRORED_PATTERNS
        ]
        with closing(sqlite3.connect(database)) as db:
            db.execute("CREATE TABLE session (id TEXT)")
        gone = self.file(str(recall.GONE_DIR.relative_to(Path.home()) / "saved.md"))

        paths = sources(self.home, self.work)
        for path in transcripts:
            self.assertTrue(any(path.is_relative_to(folder) for folder in paths), path)
        for root in {*live_roots, *mirror_roots, gone} - {database}:
            with self.subTest(root=root):
                self.assertTrue(
                    any(
                        root.is_relative_to(path) or path.is_relative_to(root)
                        for path in paths
                    )
                )
        self.assertIn(self.work / database.name, paths)

    def test_extra_history_is_covered_and_indexes_and_backups_are_excluded(
        self,
    ) -> None:
        kept = [
            self.file(name)
            for name in (
                ".codex/archived_sessions/old.jsonl",
                ".claude/projects/project/session.jsonl",
                ".claude/projects/project/session/tool-results/separate.txt",
                ".claude/projects/project/session/attachments/input.jpg",
                ".claude/projects/project/session/subagents/agent-1.jsonl",
                ".grok/sessions/project/session/chat_history.jsonl",
                ".grok/sessions/project/session/companion.sqlite",
                ".codex/sessions/2026/12/30/tool-output.bin",
                ".local/share/muse/sessions/2026/12/30/id/attachment.png",
                ".gemini/antigravity-cli/brain/session/.system_generated/logs/transcript.jsonl",
                ".gemini/antigravity-cli/brain/session/.system_generated/logs/transcript_full.jsonl",
                ".gemini/antigravity-cli/brain/session/.system_generated/logs/chunks/00000000.jsonl",
                ".gemini/antigravity-cli/brain/session/.system_generated/logs/media/input.wav",
                ".local/share/muse/sessions/2026/12/30/id/session.jsonl",
                ".local/share/recall/gone/old.md",
            )
        ]
        excluded = [
            self.file(name)
            for name in (
                ".gemini/antigravity-cli/brain/session/image.png",
                ".recall.db",
                ".local/state/recall/hosts/pro/.claude/projects/copied.jsonl",
                "Backups/air/.codex/archived_sessions/old.jsonl",
            )
        ]
        paths = sources(self.home, self.work)
        for file in kept:
            self.assertTrue(any(file.is_relative_to(path) for path in paths), file)
        for file in excluded:
            self.assertFalse(any(file.is_relative_to(path) for path in paths), file)

    def test_opencode_snapshot_includes_committed_wal_from_mirror(self) -> None:
        mirror = self.home / ".local/state/recall/hosts/air"
        database = mirror / OPENCODE_DB_RELATIVE
        database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as writer:
            mode: tuple[str] = writer.execute("PRAGMA journal_mode=WAL").fetchone()
            self.assertEqual(mode, ("wal",))
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("CREATE TABLE session (id TEXT)")
            writer.execute("INSERT INTO session VALUES ('committed')")
            writer.commit()
            writer.execute("INSERT INTO session VALUES ('pending')")

            paths = sources(mirror, self.work)
            snapshot = self.work / database.name
            self.assertEqual(paths, [snapshot])
            with closing(sqlite3.connect(snapshot)) as reader:
                self.assertEqual(
                    reader.execute("SELECT id FROM session").fetchall(),
                    [("committed",)],
                )
