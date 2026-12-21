"""Codex compresses a rollout it is done with in place, as rollout-<ts>-<uuid>.jsonl.zst.

Read as a missing .jsonl, every such session looked gone, and one compressed
before it was ever indexed was never found at all.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from compression import zstd
from pathlib import Path
from typing import override

import read_session
from support import (
    BASE_MTIME,
    Corpus,
    codex_entry,
    codex_meta,
    contents,
    index,
    pointed_at,
)

SESSION = "019e3c63-3508-78a3-b8cd-838504283d55"


def compress_in_place(path: Path) -> Path:
    """What Codex does to a rollout it is done with: the same name plus .zst, the original removed."""
    compressed = path.with_name(f"{path.name}.zst")
    compressed.write_bytes(zstd.compress(path.read_bytes()))
    path.unlink()
    os.utime(compressed, (BASE_MTIME + 1000, BASE_MTIME + 1000))
    return compressed


class CompressedCodexRollouts(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    corpus: Corpus
    db: str

    @override
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.corpus = Corpus(Path(self._tmp.name) / "corpus")
        self.db = str(Path(self._tmp.name) / "index.db")

    def rollout(self) -> Path:
        return self.corpus.codex_session(
            SESSION,
            [
                codex_meta(SESSION, cwd="/Users/tyler/Code/HandsFreeWeather"),
                codex_entry("make the radar loop smoother"),
            ],
        )

    def test_a_rollout_compressed_before_it_was_indexed_is_found(self) -> None:
        compressed = compress_in_place(self.rollout())
        index(self.corpus, self.db)
        sessions, messages = contents(self.db)
        self.assertEqual(
            sessions[str(compressed)][:3],
            (SESSION, "codex", "/Users/tyler/Code/HandsFreeWeather"),
        )
        self.assertEqual(
            list(messages[SESSION]), [("user", "make the radar loop smoother")]
        )

    def test_a_rollout_compressed_after_it_was_indexed_moves_with_its_messages(
        self,
    ) -> None:
        index(self.corpus, self.db)
        compressed = compress_in_place(self.rollout())
        index(self.corpus, self.db)
        sessions, messages = contents(self.db)
        self.assertEqual(list(sessions), [str(compressed)])
        self.assertEqual(sum(messages[SESSION].values()), 1)

    def test_a_compressed_rollout_is_not_saved_as_gone(self) -> None:
        self.rollout()
        index(self.corpus, self.db)
        compress_in_place(
            self.corpus.codex
            / "2026/01/01"
            / f"rollout-2026-01-01T00-00-00-{SESSION}.jsonl"
        )
        index(self.corpus, self.db)
        self.assertFalse((self.corpus.root / "gone").exists())

    def test_read_session_prints_a_compressed_rollout(self) -> None:
        compressed = compress_in_place(self.rollout())
        with pointed_at(self.corpus, self.db):
            printed = list(read_session.iter_messages(str(compressed)))
        self.assertEqual(printed, [("user", "make the radar loop smoother")])


if __name__ == "__main__":
    unittest.main()
