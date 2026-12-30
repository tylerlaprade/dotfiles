from __future__ import annotations

import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / ".agents/skills/recall/scripts")
)

from manifest import (
    ANTIGRAVITY_BRAIN_RELATIVE,
    MIRRORED_PATTERNS,
    MUSE_SESSIONS_RELATIVE,
    OPENCODE_DB_RELATIVE,
    OPENCODE_SNAPSHOT_NAME,
)

ADDITIONAL_ROOTS = (
    PurePath(".codex/archived_sessions"),
    PurePath(".local/share/recall/gone"),
)


@contextmanager
def sources(home: Path, work: Path) -> Generator[list[Path]]:
    transcripts_only = {ANTIGRAVITY_BRAIN_RELATIVE, MUSE_SESSIONS_RELATIVE}
    roots = dict.fromkeys(
        directory
        for directory, _ in MIRRORED_PATTERNS
        if directory not in transcripts_only
    )
    paths = [
        path for root in (*roots, *ADDITIONAL_ROOTS) if (path := home / root).is_dir()
    ]
    for directory, pattern in MIRRORED_PATTERNS:
        if directory in transcripts_only:
            paths.extend((home / directory).glob(str(pattern)))
    if any(path.resolve() != path for path in paths):
        raise ValueError("Linked transcript root")
    database = home / OPENCODE_DB_RELATIVE
    if not database.is_file():
        yield paths
        return

    snapshot = work / OPENCODE_SNAPSHOT_NAME
    snapshot.touch(mode=0o600, exist_ok=False)
    try:
        with (
            closing(
                sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)
            ) as source,
            closing(sqlite3.connect(snapshot)) as target,
        ):
            source.backup(target)
        yield [*paths, snapshot]
    finally:
        snapshot.unlink()
