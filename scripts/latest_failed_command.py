#!/opt/homebrew/bin/python3 -I
"""Usage: latest_failed_command.py TRANSCRIPT STEP

failed-command-guard.sh runs this before a commit, push, publish or deploy. It reads the end of a Claude Code or
Codex transcript, finds the session's latest finished shell command, and when that command exited nonzero prints
the PreToolUse refusal for STEP, naming the command and its exit code. It prints nothing when the latest command
succeeded, when the transcript holds no finished command, or when the transcript can't be read, since a harness
without one has no exit status to check. A command a hook denied or Tyler interrupted never ran, so it isn't counted.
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


def latest_finished(transcript: Path) -> Finished | None:
    shell_calls: dict[str, str] = {}
    latest: Finished | None = None
    for record in records(transcript):
        if record.get("isSidechain") is True:
            continue
        payload = as_json(record.get("payload"))
        item = as_json(payload.get("item"))
        if (
            payload.get("type") == "item_completed"
            and item.get("type") == "CommandExecution"
        ):
            exit_code = item.get("exit_code")
            if isinstance(exit_code, int):
                latest = Finished(codex_command(item), exit_code)
            continue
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
