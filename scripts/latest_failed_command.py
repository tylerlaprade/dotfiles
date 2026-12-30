#!/opt/homebrew/bin/python3 -I
"""Usage: latest_failed_command.py TRANSCRIPT STEP

failed-command-guard.sh runs this before a commit, push, publish or deploy. It reads the end of a Claude Code,
Codex or Antigravity transcript, finds the session's latest finished shell command, and when that command exited
nonzero prints the PreToolUse refusal for STEP, naming the command and its exit code. It prints nothing when the
latest command succeeded, when the transcript holds no finished command, or when the transcript can't be read,
since a harness without one has no exit status to check. A command a hook denied or Tyler interrupted never ran,
so it isn't counted.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterator

type JSON = dict[str, object]

TAIL_BYTES = 8 * 2**20
# Grok shows only the first 256 characters of a hook's reason.
REASON_CHARACTERS = 255
CLAUDE_EXIT = re.compile(r"^Exit code (\d+)")
ANTIGRAVITY_TASK = re.compile(
    r"Tool is running as a background task with task id:\s*(\S+)"
)
ANTIGRAVITY_FINISHED = re.compile(
    r"\A(?:The following is a <SYSTEM_MESSAGE>[^\n]*\n\n)?(?:<SYSTEM_MESSAGE>\n)?"
    r'\[Message\][^\n]* sender=(\S+)[^\n]* content=Task id "\1" finished with result:\n'
    r"(?:(?!Command output:)[^\n]*\n){0,4}Command exited with code (\d+)\b"
)


@dataclass(frozen=True)
class Finished:
    command: str
    exit_code: int


def records(transcript: Path) -> Iterator[JSON]:
    with transcript.open("rb") as lines:
        size = lines.seek(0, 2)
        _ = lines.seek(max(0, size - TAIL_BYTES))
        if size > TAIL_BYTES:
            _ = lines.readline()
        for line in lines:
            try:
                record: object = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield cast("JSON", record)


def as_json(value: object) -> JSON:
    return cast("JSON", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    return "".join(str(as_json(part).get("text", "")) for part in as_list(content))


def codex_command(item: JSON) -> str:
    parsed = [as_json(part).get("cmd") for part in as_list(item.get("parsed_cmd"))]
    if len(parsed) == 1 and isinstance(parsed[0], str):
        return parsed[0]
    command = item.get("command")
    words = as_list(command)
    return str(words[-1]) if len(words) > 0 else str(command)


def antigravity_command(args: JSON) -> str:
    raw = args.get("CommandLine")
    if not isinstance(raw, str):
        return ""
    if raw.startswith('"'):
        if raw.endswith('"'):
            try:
                decoded: object = json.loads(raw)
            except ValueError:
                return raw
            if isinstance(decoded, str):
                return decoded
        elif "<truncated " in raw:
            prefix = raw[1:].split("<truncated ", 1)[0]
            return (
                prefix.replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
            )
    return raw


def record_antigravity_calls(record: JSON, calls: dict[int, str]) -> None:
    step = record.get("step_index")
    if type(step) is not int:
        return
    for offset, raw_call in enumerate(as_list(record.get("tool_calls")), start=1):
        call = as_json(raw_call)
        if call.get("name") == "run_command":
            calls[step + offset] = antigravity_command(as_json(call.get("args")))


def observe_antigravity_step(
    record: JSON, calls: dict[int, str], tasks: dict[str, str]
) -> Finished | None:
    step = record.get("step_index")
    command = calls.get(step) if type(step) is int else None
    status = record.get("status")
    exit_code = record.get("exit_code")
    if status == "DONE" and type(exit_code) is int:
        return Finished(
            command if command is not None else "(earlier command)", exit_code
        )
    if status == "RUNNING" and command is not None:
        content = record.get("content")
        if (
            isinstance(content, str)
            and (started := ANTIGRAVITY_TASK.search(content)) is not None
        ):
            tasks[started.group(1)] = command
    return None


def observe_antigravity_message(record: JSON, tasks: dict[str, str]) -> Finished | None:
    content = record.get("content")
    if not isinstance(content, str):
        return None
    done = ANTIGRAVITY_FINISHED.match(content)
    if done is None:
        return None
    task_id, code = done.group(1), done.group(2)
    if isinstance(task_id, str) and isinstance(code, str):
        command = tasks.get(task_id, f"background task {task_id}")
        return Finished(command, int(code))
    return None


def observe_antigravity(
    record: JSON, calls: dict[int, str], tasks: dict[str, str]
) -> Finished | None:
    match record.get("type"):
        case "PLANNER_RESPONSE":
            record_antigravity_calls(record, calls)
            return None
        case "GENERIC":
            return observe_antigravity_step(record, calls, tasks)
        case "SYSTEM_MESSAGE":
            return observe_antigravity_message(record, tasks)
        case _:
            return None


def observe_codex(record: JSON) -> Finished | None:
    payload = as_json(record.get("payload"))
    item = as_json(payload.get("item"))
    if (
        payload.get("type") == "item_completed"
        and item.get("type") == "CommandExecution"
    ):
        exit_code = item.get("exit_code")
        if type(exit_code) is int:
            return Finished(codex_command(item), exit_code)
    return None


def observe_claude(record: JSON, shell_calls: dict[str, str]) -> Finished | None:
    latest: Finished | None = None
    for part in as_list(as_json(record.get("message")).get("content")):
        block = as_json(part)
        if block.get("type") == "tool_use" and block.get("name") == "Bash":
            shell_calls[str(block.get("id"))] = str(
                as_json(block.get("input")).get("command", "")
            )
        elif (
            block.get("type") == "tool_result"
            and str(block.get("tool_use_id")) in shell_calls
        ):
            command = shell_calls[str(block.get("tool_use_id"))]
            if block.get("is_error") is not True:
                latest = Finished(command, 0)
            elif (
                failed := CLAUDE_EXIT.match(result_text(block.get("content")))
            ) is not None:
                latest = Finished(command, int(failed[1]))
    return latest


def latest_finished(transcript: Path) -> Finished | None:
    shell_calls: dict[str, str] = {}
    antigravity_calls: dict[int, str] = {}
    antigravity_tasks: dict[str, str] = {}
    latest: Finished | None = None
    for record in records(transcript):
        if record.get("isSidechain") is True:
            continue
        found = observe_antigravity(record, antigravity_calls, antigravity_tasks)
        if found is None:
            found = observe_codex(record)
        if found is None:
            found = observe_claude(record, shell_calls)
        if found is not None:
            latest = found
    return latest


def refusal(finished: Finished, step: str) -> str:
    lead = (
        f"Before {step}, fix what made the last command exit {finished.exit_code} and rerun the check, "
        "or say in your reply why that was expected and run the check showing this change is ready. It was: "
    )
    room = REASON_CHARACTERS - len(lead)
    lines = finished.command.strip().splitlines()
    shown = lines[0] if len(lines) > 0 else "(empty command)"
    if len(shown) > room or len(lines) > 1:
        shown = shown[: room - 2] + " …"
    reason = lead + shown
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def main() -> int:
    match sys.argv[1:]:
        case [transcript, step]:
            try:
                finished = latest_finished(Path(transcript).expanduser())
            except OSError:
                return 0
            if finished is not None and finished.exit_code != 0:
                print(refusal(finished, step))
            return 0
        case _:
            print(__doc__, file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
