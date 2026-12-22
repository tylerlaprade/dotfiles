#!/opt/homebrew/bin/python3
"""Pretty-print a Claude Code, Codex, Grok, Antigravity, Muse Code, or OpenCode session transcript."""

from __future__ import annotations

import argparse
import json
import sys
from typing import TYPE_CHECKING

# Share the indexer's idea of what counts as text and what is harness noise,
# so this prints exactly the messages /recall can return.
from recall import (
    CODEX_SKIP_MARKERS,
    EXIT_TRANSCRIPT_GONE,
    GROK_SKIP_MARKERS,
    OPENCODE_PATH_SEP,
    TOOL_ROW_READERS,
    JSONObject,
    JSONValue,
    Message,
    antigravity_message,
    claude_turn,
    codex_turn,
    ended_note,
    grok_turn,
    muse_message,
    open_transcript,
    opencode_messages,
    parse_json,
    session_path,
    split_opencode_path,
    transcript_exists,
    turn_message,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SKIP_MARKERS: dict[str, tuple[str, ...]] = {
    "claude": (),
    "codex": CODEX_SKIP_MARKERS,
    "grok": GROK_SKIP_MARKERS,
    "antigravity": (),
    "muse": (),
}

__all__ = ["SKIP_MARKERS", "detect_format", "iter_messages", "turn_message"]


def iter_json_objects(path: str) -> Iterator[JSONObject]:
    """Every JSON object line of a transcript, skipping blank and unparseable ones."""
    with open_transcript(path) as f:
        for raw in f:
            stripped = raw.decode("utf-8", errors="replace").strip()
            if stripped == "":
                continue
            try:
                entry = parse_json(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                yield entry


def codex_entry_turn(entry: JSONObject) -> tuple[JSONValue, JSONValue] | None:
    """The role and content of a Codex entry, or None for session bookkeeping."""
    if entry.get("type", "") in ("session_meta", "event_msg", "turn_context"):
        return None
    return codex_turn(entry)


TURN_READERS: dict[str, Callable[[JSONObject], tuple[JSONValue, JSONValue] | None]] = {
    "claude": claude_turn,
    "codex": codex_entry_turn,
    "grok": grok_turn,
}


def entry_message(fmt: str, entry: JSONObject) -> Message | None:
    """The (role, text) one transcript entry contributes, or None."""
    if fmt == "antigravity":
        return antigravity_message(entry)
    if fmt == "muse":
        return muse_message(entry)
    turn = TURN_READERS[fmt](entry)
    return turn_message(*turn, SKIP_MARKERS[fmt]) if turn is not None else None


def iter_messages(path: str, *, tools: bool = False) -> Iterator[Message]:
    """Yield (role, text) pairs from a session, auto-detecting format.

    With `tools`, each tool call follows the turn that made it as a "tool"
    row, in the form the index holds it.
    """
    if OPENCODE_PATH_SEP in path:
        db_path, session_id = split_opencode_path(path)
        yield from opencode_messages(db_path, session_id, tools=tools)
        return

    fmt = detect_format(path)
    for entry in iter_json_objects(path):
        # Skip Codex state snapshots (legacy)
        if entry.get("record_type") == "state":
            continue
        message = entry_message(fmt, entry)
        if message is not None:
            yield message
        if tools:
            yield from TOOL_ROW_READERS[fmt](entry)


def detect_format_from_entry(entry: JSONObject) -> str | None:
    """The format one entry gives away, or None when it could be any of them."""
    detected = (
        (
            "muse",
            "retained_frame" in entry
            or ("payload_type" in entry and "stream" in entry),
        ),
        ("codex", entry.get("record_type") == "state"),
        ("claude", "parentUuid" in entry or "message" in entry),
        (
            "codex",
            ("id" in entry and "instructions" in entry)
            or entry.get("type") == "session_meta",
        ),
        (
            "grok",
            entry.get("type") in ("reasoning", "tool_result")
            or "synthetic_reason" in entry,
        ),
    )
    return next((name for name, matched in detected if matched), None)


def detect_format(path: str) -> str:
    """Detect the harness that wrote a session file."""
    path_obj = session_path(path)
    if (
        path_obj.name == "chat_history.jsonl"
        or "/.grok/sessions/" in path_obj.as_posix()
    ):
        return "grok"
    if (
        path_obj.name == "transcript.jsonl"
        or "/antigravity-cli/" in path_obj.as_posix()
    ):
        return "antigravity"
    for entry in iter_json_objects(path):
        fmt = detect_format_from_entry(entry)
        if fmt is not None:
            return fmt
    return "claude"


class Arguments(argparse.Namespace):
    path: str
    pretty: bool
    tools: bool


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pretty-print a Claude Code, Codex, Grok, Antigravity, Muse Code, or OpenCode session transcript"
    )
    parser.add_argument(
        "path", help="Path to a session .jsonl file, or <opencode.db>#<session id>"
    )
    parser.add_argument(
        "--pretty", action="store_true", help="Human-readable output instead of JSON"
    )
    parser.add_argument(
        "--tools",
        action="store_true",
        help="Also print each tool call, as recall indexes it, after the turn that made it",
    )
    args = parser.parse_args(namespace=Arguments())

    if not transcript_exists(args.path):
        print(
            f"Transcript gone: {args.path} no longer exists; only the search index remembers this session.",
            file=sys.stderr,
        )
        sys.exit(EXIT_TRANSCRIPT_GONE)

    ended = ended_note(args.path)
    if ended is not None:
        print(f"ENDED: {ended}", file=sys.stderr)

    if args.pretty:
        for role, text in iter_messages(args.path, tools=args.tools):
            print(f"--- {role} ---")
            print(text[:500])
            print()
    else:
        msgs = [
            {"role": role, "text": text}
            for role, text in iter_messages(args.path, tools=args.tools)
        ]
        print(json.dumps(msgs, indent=2))


if __name__ == "__main__":
    main()
