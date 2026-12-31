"""What a Mac holds that recall indexes, and the record of what another Mac has copied.

Everything here uses only the standard library: mirror.py sends this file's source to another Mac, which runs
write_export there to list its own session files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
from pathlib import Path, PurePath
from typing import NamedTuple, cast

STATE_DIR = Path.home() / ".local" / "state" / "recall"
MIRROR_DIR = STATE_DIR / "hosts"
RECORD_DIR = STATE_DIR / "records"
EXPORT_DIR_RELATIVE = PurePath(".local", "state", "recall", "export")
MANIFEST_NAME = "manifest.json"
REQUESTS_NAME = "requests.json"
RESULTS_NAME = "results.json"
PARTS_NAME = "parts"
OPENCODE_SNAPSHOT_NAME = "opencode.db"

CLAUDE_PROJECTS_RELATIVE = PurePath(".claude", "projects")
CODEX_SESSIONS_RELATIVE = PurePath(".codex", "sessions")
CODEX_ARCHIVED_RELATIVE = PurePath(".codex", "archived_sessions")
GROK_SESSIONS_RELATIVE = PurePath(".grok", "sessions")
ANTIGRAVITY_BRAIN_RELATIVE = PurePath(".gemini", "antigravity-cli", "brain")
MUSE_SESSIONS_RELATIVE = PurePath(".local", "share", "muse", "sessions")
OPENCODE_DB_RELATIVE = PurePath(".local", "share", "opencode", "opencode.db")

COMPRESSED = ".zst"
ANTIGRAVITY_TRANSCRIPT = PurePath("*", ".system_generated", "logs", "transcript.jsonl")
MUSE_TRANSCRIPT = PurePath("*", "*", "*", "*", "session.jsonl")
MUSE_SUBAGENT_TRANSCRIPT = PurePath(
    "*", "*", "*", "*", "subagent", "*", "session.jsonl"
)

MIRRORED_PATTERNS: tuple[tuple[PurePath, PurePath], ...] = (
    (CLAUDE_PROJECTS_RELATIVE, PurePath("**", "*.jsonl")),
    (CODEX_SESSIONS_RELATIVE, PurePath("**", "*.jsonl")),
    (CODEX_SESSIONS_RELATIVE, PurePath("**", f"*.jsonl{COMPRESSED}")),
    (CODEX_ARCHIVED_RELATIVE, PurePath("**", "*.jsonl")),
    (CODEX_ARCHIVED_RELATIVE, PurePath("**", f"*.jsonl{COMPRESSED}")),
    (GROK_SESSIONS_RELATIVE, PurePath("**", "chat_history.jsonl")),
    (GROK_SESSIONS_RELATIVE, PurePath("**", "summary.json")),
    (ANTIGRAVITY_BRAIN_RELATIVE, ANTIGRAVITY_TRANSCRIPT),
    (MUSE_SESSIONS_RELATIVE, MUSE_TRANSCRIPT),
    (MUSE_SESSIONS_RELATIVE, MUSE_SUBAGENT_TRANSCRIPT),
)


class Entry(NamedTuple):
    """One file another Mac holds: where it goes in the copy, where to read it, and its size and mtime now."""

    destination: str
    source: str
    size: int
    mtime_ns: int


def signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def opencode_entry(home: Path) -> list[Entry]:
    database = home / OPENCODE_DB_RELATIVE
    if not database.is_file():
        return []
    snapshot = home / EXPORT_DIR_RELATIVE / OPENCODE_SNAPSHOT_NAME
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.unlink(missing_ok=True)
    source = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    sizes = [
        signature(path) for path in (database, Path(f"{database}-wal")) if path.exists()
    ]
    return [
        Entry(
            OPENCODE_DB_RELATIVE.as_posix(),
            (EXPORT_DIR_RELATIVE / OPENCODE_SNAPSHOT_NAME).as_posix(),
            sum(size for size, _ in sizes),
            max(mtime for _, mtime in sizes),
        )
    ]


def session_entries(home: Path) -> list[Entry]:
    entries: list[Entry] = []
    for directory, pattern in MIRRORED_PATTERNS:
        for path in sorted(
            (home / directory).glob(str(pattern), recurse_symlinks=True)
        ):
            if path.is_file():
                size, mtime_ns = signature(path)
                relative = path.relative_to(home).as_posix()
                entries.append(Entry(relative, relative, size, mtime_ns))
    return entries


def write_export() -> None:
    home = Path.home()
    entries = [*session_entries(home), *opencode_entry(home)]
    manifest = {
        "hostname": socket.gethostname(),
        "entries": [entry._asdict() for entry in entries],
    }
    target = home / EXPORT_DIR_RELATIVE / MANIFEST_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(f".{os.getpid()}.partial")
    partial.write_text(json.dumps(manifest), encoding="utf-8")
    partial.replace(target)


def stale(entries: list[Entry], record: dict[str, tuple[int, int]]) -> list[Entry]:
    return [
        entry
        for entry in entries
        if record.get(entry.destination) != (entry.size, entry.mtime_ns)
    ]


def prefix_digest(path: Path, length: int) -> str:
    digest = hashlib.sha256()
    remaining = length
    with path.open("rb") as handle:
        while remaining > 0:
            chunk = handle.read(min(remaining, 1 << 20))
            if chunk == b"":
                break
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def write_parts() -> None:
    home = Path.home()
    export = home / EXPORT_DIR_RELATIVE
    requests = cast(
        "list[dict[str, str | int]]",
        json.loads((export / REQUESTS_NAME).read_text(encoding="utf-8")),
    )
    parts = export / PARTS_NAME
    shutil.rmtree(parts, ignore_errors=True)
    parts.mkdir(parents=True)
    results: dict[str, bool] = {}
    for request in requests:
        path = home / str(request["source"])
        offset = int(request["offset"])
        try:
            with path.open("rb") as source:
                matches = (
                    path.stat().st_size >= offset
                    and prefix_digest(path, offset) == request["sha256"]
                )
                if matches:
                    source.seek(offset)
                    with (parts / str(request["id"])).open("wb") as target:
                        shutil.copyfileobj(source, target)
        except OSError:
            matches = False
        results[str(request["id"])] = matches
    (export / RESULTS_NAME).write_text(json.dumps(results), encoding="utf-8")
