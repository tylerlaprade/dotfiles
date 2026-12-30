from __future__ import annotations

import json
import os
import re
import stat
import sys
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

type Record = dict[str, object]

parse_json: Callable[[bytes], object] = json.loads
HEADER = re.compile(r"\*\*\* (Add|Delete|Update) File: (.+)")
CONTROL = re.compile(
    r"(?:^|[._-])(?:hooks?|settings|rules?|permissions?|polic(?:y|ies)|approvals?|guard)(?:$|[._-])"
)
INSTRUCTIONS = {
    ".claude.json",
    ".git",
    ".gitconfig",
    ".mcp.json",
    "agents.md",
    "agents.override.md",
    "claude.md",
    "claude.local.md",
    "gemini.md",
    "skill.md",
    "config.toml",
    "requirements.toml",
    "leads.json",
    "opencode.json",
    "opencode.jsonc",
    "codex-worker-until",
    "claude-prompt-broker.sh",
    "codex_review.py",
    "outward_acts.py",
    "approve-install",
    "codex-send",
    "spawn-session.sh",
    "resume.sh",
}


def record(value: object) -> Record:
    return cast("Record", value) if isinstance(value, dict) else {}


def take_lines(lines: deque[str], prefixes: tuple[str, ...]) -> bool:
    before = len(lines)
    while lines[0].startswith(prefixes):
        lines.popleft()
    return len(lines) < before


def update_body(lines: deque[str]) -> bool:
    while True:
        if lines[0] == "@@" or lines[0].startswith("@@ "):
            lines.popleft()
        if not take_lines(lines, (" ", "+", "-")):
            return False
        if lines[0] == "*** End of File":
            lines.popleft()
        if not lines[0].startswith("@@"):
            return True


def patch_paths(patch: str) -> list[str]:
    lines = deque(patch.replace("\r\n", "\n").removesuffix("\n").split("\n"))
    if lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        return []
    lines.popleft()
    paths: list[str] = []
    while len(lines) > 1:
        header = HEADER.fullmatch(lines.popleft())
        if header is None:
            return []
        paths.append(header[2])
        match header[1]:
            case "Add":
                if not take_lines(lines, ("+",)):
                    return []
            case "Delete":
                continue
            case "Update":
                if lines[0].startswith("*** Move to: "):
                    paths.append(lines.popleft().removeprefix("*** Move to: "))
                if not update_body(lines):
                    return []
            case _:
                raise ValueError(header[1])
    return paths


def protected(path: Path) -> bool:
    for part in path.parts:
        name = part.casefold()
        if (
            name in INSTRUCTIONS
            or CONTROL.search(name) is not None
            or name.endswith((".config.toml", ".gitconfig"))
        ):
            return True
    return False


def single_file(path: Path) -> bool:
    try:
        metadata = path.stat()
    except FileNotFoundError:
        return True
    return stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1


def project_file(root: Path, name: str) -> bool:
    if (
        name == ""
        or name != name.strip()
        or not name.isprintable()
        or name.startswith(("~", "//"))
        or name.endswith("/")
        or ":" in name
        or "\\" in name
    ):
        return False
    path = root / name
    normalized = Path(os.path.normpath(path))
    resolved = Path(os.path.realpath(path, strict=os.path.ALLOW_MISSING))
    if ".." in path.parts and resolved != Path(
        os.path.realpath(normalized, strict=os.path.ALLOW_MISSING)
    ):
        return False
    return (
        root in normalized.parents
        and root in resolved.parents
        and not protected(normalized.relative_to(root))
        and not protected(resolved.relative_to(root))
        and single_file(resolved)
    )


def project_patch(request: Record) -> bool:
    command = record(request.get("tool_input")).get("command")
    cwd = request.get("cwd")
    if not isinstance(command, str) or not isinstance(cwd, str):
        return False
    root = Path(cwd)
    if not root.is_absolute() or not root.is_dir():
        return False
    root = root.resolve(strict=True)
    paths = patch_paths(command)
    return len(paths) > 0 and all(project_file(root, name) for name in paths)


if __name__ == "__main__":
    try:
        sys.exit(0 if project_patch(record(parse_json(sys.stdin.buffer.read()))) else 1)
    except OSError, ValueError:
        sys.exit(1)
