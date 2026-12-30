#!/opt/homebrew/bin/python3
"""Report live agent health, native turn failures, prompts and work left in flight.

With --auto-mode, import Codex worker denials and report Claude sessions in auto
mode in the last --days days: the sessions, the tool calls made in auto mode,
each block with its reason and input, and the approval prompts. Auto mode turns
its third block in a row into a prompt, which the block log never sees, so a
prompt that follows two or more logged blocks counts as one after repeated
blocks. Probes, the sessions in a temporary folder, are left out.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import mmap
import os
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from compression import zstd
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

type JSON = dict[str, object]

parse_json: Callable[[str], object] = json.loads

HOME = Path.home()
LEADS = HOME / ".local/share/agents/current/bossman/bin/leads"
TAIL_BYTES = 400_000
RECENT_MESSAGES = 6
SUBAGENT_WINDOW_HOURS = 6
LISTED = ("problems", "subagents", "background_tasks")
AUTO_MODE = b'"permissionMode":"auto"'
TEMPORARY = ("/private/tmp/", "/private/var/folders/")
QUESTIONS = {"AskUserQuestion", "ExitPlanMode"}
REPEATED = 2
SECONDS_PER_DAY = 86_400


def read_json(path: Path) -> JSON | None:
    try:
        return json_object(path.read_text())
    except OSError, UnicodeDecodeError:
        return None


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


def json_object(text: object) -> JSON | None:
    if not isinstance(text, str):
        return None
    try:
        value = parse_json(text)
    except ValueError:
        return None
    return cast("JSON", value) if isinstance(value, dict) else None


def rows_of(path: Path) -> Iterator[JSON]:
    if not path.exists():
        return
    with (
        zstd.open(path, "rt", encoding="utf-8", errors="replace")
        if path.suffix == ".zst"
        else path.open(encoding="utf-8", errors="replace")
    ) as handle:
        for line in handle:
            if (row := json_object(line)) is not None:
                yield row


def ran_in_auto_mode(transcript: Path) -> bool:
    if transcript.stat().st_size == 0:
        return False
    with (
        transcript.open("rb") as handle,
        mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as text,
    ):
        return text.find(AUTO_MODE) >= 0


def seconds(row: JSON) -> float:
    stamp = row.get("timestamp", row.get("time"))
    return datetime.fromisoformat(stamp).timestamp() if isinstance(stamp, str) else 0


def tool_calls(row: JSON) -> list[str]:
    message = row.get("message")
    content = (
        cast("JSON", message).get("content") if isinstance(message, dict) else None
    )
    if row.get("type") != "assistant" or not isinstance(content, list):
        return []
    return [
        str(block.get("id"))
        for block in cast("list[JSON]", content)
        if block.get("type") == "tool_use"
    ]


def auto_mode_session(transcript: Path, start: float) -> JSON | None:
    rows = list(rows_of(transcript))
    cwd = next((str(row["cwd"]) for row in rows if row.get("cwd") is not None), "")
    if cwd.startswith(TEMPORARY):
        return None
    name = "-"
    mode: object = None
    switches: list[tuple[float, object]] = []
    calls: set[str] = set()
    for row in rows:
        name = str(row.get("customTitle", name))
        mode = row.get("permissionMode", mode)
        at = seconds(row)
        if at == 0:
            continue
        if len(switches) == 0 or switches[-1][1] != mode:
            switches.append((at, mode))
        if mode == "auto" and at >= start:
            calls.update(tool_calls(row))
    for path in (transcript.with_suffix("") / "subagents").rglob("*.jsonl"):
        for row in rows_of(path):
            at = seconds(row)
            if at < start:
                continue
            modes = [switched for since, switched in switches if since <= at]
            if len(modes) > 0 and modes[-1] == "auto":
                calls.update(tool_calls(row))
    in_span = any(
        switched == "auto"
        and (index + 1 == len(switches) or switches[index + 1][0] >= start)
        for index, (_, switched) in enumerate(switches)
    )
    return (
        {"session": transcript.stem, "name": name, "cwd": cwd, "tool_calls": len(calls)}
        if in_span
        else None
    )


def auto_mode_prompts(start: float, blocks: list[JSON]) -> list[JSON]:
    blocked: dict[object, list[float]] = defaultdict(list)
    for block in blocks:
        blocked[block.get("session")].append(seconds(block))
    prompts: dict[object, JSON] = {}
    last: dict[object, float] = {}
    for row in rows_of(HOME / ".local/state/agents/claude-permission-prompts.jsonl"):
        if (
            row.get("permission_mode") != "auto"
            or row.get("tool_name") in QUESTIONS
            or str(row.get("cwd")).startswith(TEMPORARY)
            or row.get("prompt_id") in prompts
        ):
            continue
        session = row.get("session_id")
        at = float(str(row["prompt_id"])[:10])
        before = sum(
            1 for time in blocked[session] if last.get(session, 0) < time <= at + 1
        )
        last[session] = at
        prompts[row.get("prompt_id")] = {
            "session": session,
            "time": datetime.fromtimestamp(at, UTC).isoformat(),
            "tool": row.get("tool_name"),
            "input": json.dumps(row.get("tool_input")),
            "blocks_before": before,
        }
    return [prompt for prompt in prompts.values() if seconds(prompt) >= start]


def review_action(payload: JSON) -> JSON | None:
    if payload.get("role") != "user":
        return None
    match cast("list[JSON]", payload.get("content", [])):
        case [
            *_,
            {"text": "Planned action JSON:\n"},
            {"text": action},
            {"text": ">>> APPROVAL REQUEST END\n"},
        ]:
            return json_object(action)
        case _:
            return None


def codex_denials(path: Path, workers: set[str]) -> Iterator[JSON]:
    rows = rows_of(path)
    meta = cast("JSON", next(rows, {}).get("payload", {}))
    parent = str(meta.get("parent_thread_id"))
    cwd = str(meta.get("cwd"))
    if parent not in workers or str(Path(cwd).resolve()).startswith(TEMPORARY):
        return
    actions: dict[str, JSON] = {}
    for row in rows:
        payload = cast("JSON", row.get("payload", {}))
        if (
            row.get("type") == "response_item"
            and (action := review_action(payload)) is not None
        ):
            metadata = cast(
                "JSON", payload.get("internal_chat_message_metadata_passthrough", {})
            )
            if isinstance(turn := metadata.get("turn_id"), str):
                actions[turn] = action
        if row.get("type") != "event_msg" or payload.get("type") != "task_complete":
            continue
        turn = str(payload.get("turn_id"))
        action = actions.pop(turn, None)
        decision = json_object(payload.get("last_agent_message"))
        if (
            action is not None
            and decision is not None
            and decision.get("outcome") == "deny"
        ):
            yield {
                "time": row["timestamp"],
                "session": parent,
                "name": f"Codex {parent}",
                "cwd": cwd,
                "tool": action["tool"],
                "input": json.dumps(action, ensure_ascii=False)[:2000],
                "reason": decision.get("rationale"),
                "review_turn": turn,
                "harness": "codex",
            }


def import_codex_denials(log: Path) -> None:
    home = HOME / ".codex"
    workers = {
        p.name.removeprefix("worker-").removesuffix(".config.toml")
        for p in home.glob("worker-*.config.toml")
        if p.is_symlink()
    }
    if len(workers) == 0:
        return
    state = home / "state_5.sqlite"
    with closing(sqlite3.connect(f"{state.as_uri()}?mode=ro", uri=True)) as db:
        enrolled = cast(
            "list[tuple[str]]",
            db.execute(
                """
                WITH RECURSIVE enrolled(id) AS (
                    SELECT value FROM json_each(?)
                    UNION
                    SELECT child_thread_id FROM thread_spawn_edges
                    JOIN enrolled ON parent_thread_id = enrolled.id
                )
                SELECT id FROM enrolled
                """,
                (json.dumps(sorted(workers)),),
            ).fetchall(),
        )
        paths = cast(
            "list[tuple[str]]",
            db.execute(
                "SELECT rollout_path FROM threads WHERE thread_source='guardian_review'"
            ).fetchall(),
        )
    sessions = {session for (session,) in enrolled}
    blocks = [
        block for (path,) in paths for block in codex_denials(Path(path), sessions)
    ]
    if len(blocks) == 0:
        return
    log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with os.fdopen(
        os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab", buffering=0
    ) as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        seen = {row.get("review_turn") for row in rows_of(log)}
        for block in blocks:
            turn = block["review_turn"]
            if turn not in seen:
                handle.write((json.dumps(block, ensure_ascii=False) + "\n").encode())
                seen.add(turn)


def auto_mode(days: float) -> JSON:
    start = time.time() - days * SECONDS_PER_DAY
    log = HOME / ".local/state/agents/auto-mode/blocks.jsonl"
    import_codex_denials(log)
    blocks = [
        block
        for block in rows_of(log)
        if not str(block.get("cwd")).startswith(TEMPORARY)
    ]
    sessions = [
        session
        for transcript in sorted((HOME / ".claude/projects").glob("*/*.jsonl"))
        if transcript.stat().st_mtime >= start and ran_in_auto_mode(transcript)
        for session in [auto_mode_session(transcript, start)]
        if session is not None
    ]
    return {
        "days": days,
        "sessions": sessions,
        "blocks": [block for block in blocks if seconds(block) >= start],
        "prompts": auto_mode_prompts(start, blocks),
    }


def shown_input(entry: JSON) -> str:
    text = str(entry.get("input"))
    value = json_object(text)
    command = value.get("command") if value is not None else None
    if isinstance(command, list):
        match cast("list[object]", command):
            case [_, "-lc", str(script)]:
                return script
            case _:
                return text
    return command if isinstance(command, str) else text


def print_auto_mode(report: JSON) -> None:
    sessions = cast("list[JSON]", report["sessions"])
    blocks = cast("list[JSON]", report["blocks"])
    prompts = cast("list[JSON]", report["prompts"])
    names = {session["session"]: session["name"] for session in sessions}
    calls = sum(cast("int", session["tool_calls"]) for session in sessions)
    repeated = [
        prompt for prompt in prompts if cast("int", prompt["blocks_before"]) >= REPEATED
    ]
    print(
        f"Last {report['days']} days: {len(sessions)} sessions in auto mode, {calls} tool calls, {len(blocks)} blocks, "
        f"{len(prompts)} approval prompts, {len(repeated)} of them after repeated blocks."
    )
    if (codex_count := sum(block.get("harness") == "codex" for block in blocks)) > 0:
        print(
            f"  {codex_count} of the blocks came from Codex workers. Session, tool and prompt counts cover Claude only."
        )
    for session in sessions:
        print(
            f"  {session['name']} [{str(session['session'])[:8]}] {session['tool_calls']} calls, {session['cwd']}"
        )
    reasons: dict[str, list[JSON]] = defaultdict(list)
    for block in blocks:
        reasons[str(block.get("reason"))].append(block)
    for reason, listed in sorted(reasons.items(), key=lambda item: -len(item[1])):
        print(f"{len(listed)} blocked: {reason}")
        for block in listed:
            print(
                f"  {block['time']} {block.get('name')} {block.get('tool')}: {shown_input(block)}"
            )
            if isinstance(note := block.get("review_note"), str):
                print(f"    {note}")
    for prompt in prompts:
        print(
            f"prompt after {prompt['blocks_before']} blocks: {prompt['time']} {names.get(prompt['session'], prompt['session'])} "
            f"{prompt['tool']}: {shown_input(prompt)}"
        )


def has_news(entry: JSON) -> bool:
    return (
        any(len(cast("list[str]", entry[label])) > 0 for label in LISTED)
        or entry["status"] != "idle"
    )


class Args(argparse.Namespace):
    json: bool = False
    all: bool = False
    auto_mode: bool = False
    days: float = 7


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--all", action="store_true", help="include sessions with nothing to report"
    )
    parser.add_argument(
        "--auto-mode", action="store_true", help="report on auto mode instead"
    )
    parser.add_argument(
        "--days", type=float, default=7, help="how far back --auto-mode looks"
    )
    args = parser.parse_args(namespace=Args())
    if args.auto_mode:
        found = auto_mode(args.days)
        if args.json:
            print(json.dumps(found, indent=1))
        else:
            print_auto_mode(found)
        return 0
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
