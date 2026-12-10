#!/opt/homebrew/bin/python3
"""Report live agent health, native turn failures, prompts and work left in flight."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

type JSON = dict[str, object]

parse_json: Callable[[str], object] = json.loads

HOME = Path.home()
LEADS = HOME / ".local/share/agents/current/bossman/bin/leads"
TAIL_BYTES = 400_000
RECENT_MESSAGES = 6
SUBAGENT_WINDOW_HOURS = 6
LISTED = ("problems", "subagents", "background_tasks")


def read_json(path: Path) -> JSON | None:
    try:
        value = parse_json(path.read_text())
    except OSError, ValueError:
        return None
    return cast("JSON", value) if isinstance(value, dict) else None


def alive(pid: object) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def tail_rows(path: Path, size: int = TAIL_BYTES) -> list[JSON]:
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - size))
        lines = handle.read().decode("utf-8", "replace").splitlines()[1:]
    rows: list[JSON] = []
    for line in lines:
        try:
            value = parse_json(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            rows.append(cast("JSON", value))
    return rows


def content_text(row: JSON) -> str:
    message = row.get("message")
    content = (
        cast("JSON", message).get("content") if isinstance(message, dict) else None
    )
    return content if isinstance(content, str) else json.dumps(content)


def turn_problems(rows: list[JSON]) -> list[str]:
    turns = [
        row
        for row in rows
        if row.get("type") in {"user", "assistant"}
        and row.get("isSidechain") is not True
    ]
    problems: set[str] = set()
    for row in turns[-RECENT_MESSAGES:]:
        text = content_text(row)
        if row.get("isApiErrorMessage") is True or "API Error" in text[:300]:
            problems.add("went to sleep" if "went to sleep" in text else "api error")
        if "Tool call interrupted" in text or "Request interrupted" in text:
            problems.add("interrupted call")
    return sorted(problems)


def subagents(transcript: Path, now: float) -> list[str]:
    folder = transcript.with_suffix("") / "subagents"
    found: list[str] = []
    for path in sorted(
        folder.glob("*.jsonl"), key=lambda item: item.stat().st_mtime, reverse=True
    ):
        age_minutes = (now - path.stat().st_mtime) / 60
        if age_minutes > SUBAGENT_WINDOW_HOURS * 60:
            break
        turns = [
            row
            for row in tail_rows(path, 200_000)
            if row.get("type") in {"user", "assistant"}
        ]
        last = turns[-1] if len(turns) > 0 else {}
        message = last.get("message")
        stop = (
            cast("JSON", message).get("stop_reason")
            if isinstance(message, dict)
            else None
        )
        ending = (
            "finished" if stop == "end_turn" else f"last {last.get('type', '?')} entry"
        )
        found.append(
            f"{path.stem.removeprefix('agent-')[:28]} ({age_minutes:.0f}m ago, {ending})"
        )
    return found


def task_label(task: JSON) -> str:
    description = task.get("description")
    kind = task.get("type")
    name = description if description not in (None, "") else task.get("id")
    return f"{name} ({kind if kind not in (None, '') else '?'})"


def background_tasks() -> dict[str, list[str]]:
    store = HOME / ".config/session-guard/active-sessions.json"
    try:
        records = parse_json(store.read_text())
    except OSError, ValueError:
        return {}
    tasks: dict[str, list[str]] = {}
    for record in cast("list[JSON]", records) if isinstance(records, list) else []:
        listed = record.get("background_tasks")
        if isinstance(listed, list) and len(cast("list[JSON]", listed)) > 0:
            names = [task_label(task) for task in cast("list[JSON]", listed)]
            tasks[str(record.get("session_id"))] = names
    return tasks


def runtime_records() -> list[JSON]:
    if not LEADS.exists():
        raise RuntimeError(
            "agent-sweep: required native session discovery is missing; install the existing agents tools"
        )
    result = subprocess.run(
        [str(LEADS), "sessions"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"agent-sweep: native session discovery failed: {result.stderr.strip()}"
        )
    records = parse_json(result.stdout)
    if not isinstance(records, dict):
        raise TypeError("agent-sweep: leads sessions returned no session map")
    return [
        cast("JSON", row)
        for row in cast("dict[str, object]", records).values()
        if isinstance(row, dict)
        and cast("JSON", row).get("harness", "claude") != "claude"
    ]


def native_health(record: JSON, now: float) -> JSON:
    updated = record.get("statusUpdatedAt")
    path = record.get("transcriptPath")
    transcript = Path(path) if isinstance(path, str) and path != "" else None
    modified = (
        transcript.stat().st_mtime
        if transcript is not None and transcript.exists()
        else None
    )
    last_entry = (
        datetime.fromtimestamp(modified, UTC).isoformat()
        if modified is not None
        else None
    )
    turn = record.get("turn")
    failed = isinstance(turn, dict) and cast("JSON", turn).get("status") == "failed"
    backgrounds = record.get("backgroundTasks")
    name = record.get("name")
    return {
        "name": name if name not in (None, "") else record.get("sessionId"),
        "session": record.get("sessionId"),
        "harness": record.get("harness"),
        "cwd": record.get("cwd"),
        "status": record.get("status"),
        "waiting_for": record.get("waitingFor"),
        "status_minutes": round((now - updated / 1000) / 60)
        if isinstance(updated, (int, float))
        else None,
        "last_entry": last_entry,
        "problems": ["api error"] if failed or record.get("status") == "error" else [],
        "subagents": [],
        "background_tasks": [
            task_label(cast("JSON", task))
            for task in cast("list[object]", backgrounds)
            if isinstance(task, dict)
        ]
        if isinstance(backgrounds, list)
        else [],
        "turn": turn,
    }


def sweep() -> list[JSON]:
    now = time.time()
    in_flight = background_tasks()
    report: list[JSON] = []
    for path in sorted((HOME / ".claude/sessions").glob("*.json")):
        native = read_json(path)
        if native is None or not alive(native.get("pid")):
            continue
        session_id = str(native.get("sessionId"))
        transcript = next(
            (HOME / ".claude/projects").glob(f"*/{session_id}.jsonl"), None
        )
        rows = tail_rows(transcript) if transcript is not None else []
        stamps = [
            str(row.get("timestamp"))
            for row in rows
            if row.get("timestamp") not in (None, "")
        ]
        updated = native.get("statusUpdatedAt")
        name = native.get("name")
        report.append(
            {
                "name": name if name not in (None, "") else "-",
                "session": session_id,
                "cwd": native.get("cwd"),
                "status": native.get("status"),
                "waiting_for": native.get("waitingFor"),
                "status_minutes": round((now - updated / 1000) / 60)
                if isinstance(updated, (int, float))
                else None,
                "last_entry": stamps[-1] if len(stamps) > 0 else None,
                "problems": turn_problems(rows),
                "subagents": subagents(transcript, now)
                if transcript is not None
                else [],
                "background_tasks": in_flight.get(session_id, []),
            }
        )
    report.extend(native_health(record, now) for record in runtime_records())
    return report


def has_news(entry: JSON) -> bool:
    return (
        any(len(cast("list[str]", entry[label])) > 0 for label in LISTED)
        or entry["status"] != "idle"
    )


class Args(argparse.Namespace):
    json: bool = False
    all: bool = False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--all", action="store_true", help="include sessions with nothing to report"
    )
    args = parser.parse_args(namespace=Args())
    report = sweep()
    if args.json:
        print(json.dumps(report, indent=1))
        return 0
    for entry in report:
        if not (args.all or has_news(entry)):
            continue
        waiting = (
            f" waiting for {entry['waiting_for']}"
            if entry["waiting_for"] not in (None, "")
            else ""
        )
        print(
            f"{entry['name']} [{str(entry['session']) if entry.get('harness') is not None else str(entry['session'])[:8]}] {entry['status']}{waiting}, "
            f"status {entry['status_minutes']}m old, last entry {entry['last_entry']}"
        )
        for label in LISTED:
            items = cast("list[str]", entry[label])
            if len(items) > 0:
                print(f"  {label.replace('_', ' ')}: {'; '.join(items)}")
    quiet = sum(1 for entry in report if not has_news(entry))
    print(
        f"{len(report)} live sessions; {quiet} idle with nothing in flight{'' if args.all else ' (hidden; --all shows them)'}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
