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


TAB_OPTIONS = {
    "allowedOrigins",
    "browser",
    "group",
    "keepOpen",
    "keepVisible",
    "newWindow",
    "readOnly",
    "windowOf",
}
READ_OPTIONS: dict[str, set[str]] = {
    "status": set(),
    "tabs": TAB_OPTIONS | {"action", "id", "url"},
    "navigate": TAB_OPTIONS | {"action", "tab", "timeout", "url", "waitUntil"},
    "snapshot": {
        "tab",
        "compact",
        "context",
        "delta",
        "depth",
        "diff",
        "find",
        "frames",
        "interactive",
        "maxItems",
        "mode",
        "timeout",
        "within",
    },
    "screenshot": {
        "tab",
        "clip",
        "format",
        "fullPage",
        "labels",
        "maxLabels",
        "quality",
        "ref",
        "scale",
        "selector",
        "timeoutMs",
    },
    "scroll": {"tab", "deltaX", "deltaY", "ref", "selector", "timeout", "to"},
    "wait_for": {
        "tab",
        "exact",
        "load",
        "ms",
        "ref",
        "selector",
        "state",
        "text",
        "textGone",
        "timeout",
        "url",
        "urlRegex",
    },
}


def browse_read(tool: str, options: Record) -> bool:
    if tool not in READ_OPTIONS or not options.keys() <= READ_OPTIONS[tool]:
        return False
    if tool == "tabs":
        if options.get("action", "list") == "list":
            return options.keys() <= {"action", "group"}
        if options.get("action") != "new":
            return False
    elif tool == "navigate":
        if options.get("action", "goto") != "goto" or "url" not in options:
            return False
    else:
        return True
    url = options.get("url", "about:blank")
    return isinstance(url, str) and (
        url == "about:blank"
        or re.fullmatch(r"https?://[^\s\\]+", url, re.IGNORECASE) is not None
    )


STRING = r"""(?:"[^"\\\r\n]*"|'[^'\\\r\n]*')"""
NUMBER = r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?"
PROPERTY = re.compile(
    rf"""\s*([a-zA-Z]+|"[a-zA-Z]+"|'[a-zA-Z]+')\s*:\s*({STRING}|{NUMBER}|true|false)\s*(,|$)"""
)
CALL = re.compile(r"(?:return\s+)?(?:await\s+)?([a-zA-Z_.]+)\((.*)\)", re.DOTALL)
READ_ELEMENT = re.compile(
    rf"""(?:return\s+)?(?:await\s+)?(?:ref|page\.(?:locator|getByText|getByLabel|getByTestId))\(\s*{STRING}\s*\)\.(?:innerText|innerHTML|textContent|isVisible|isHidden|count|allTextContents)\(\s*\)"""
)


def literal_options(text: str) -> Record | None:
    if text == "":
        return {}
    if not (text.startswith("{") and text.endswith("}")):
        return None
    body = text[1:-1].strip()
    options: Record = {}
    offset = 0
    while offset < len(body):
        field = PROPERTY.match(body, offset)
        if field is None:
            return None
        key: str = field.group(1).strip("\"'")
        value: str = field.group(2)
        if key in options:
            return None
        options[key] = value[1:-1] if value.startswith(('"', "'")) else value
        offset = field.end()
    return options


READ_ARGUMENTS = {
    "page.title": "",
    "page.url": "",
    "page.content": "",
    "screenshotWithLabels": "",
    "page.waitForTimeout": NUMBER,
    "page.waitForSelector": STRING,
    "page.waitForURL": STRING,
    "page.waitForLoadState": rf"(?:{STRING})?",
    "page.mouse.wheel": rf"{NUMBER}\s*,\s*{NUMBER}",
}


def open_page(arguments: str) -> bool:
    call = re.fullmatch(rf"({STRING})(?:\s*,\s*(\{{.*\}}))?", arguments, re.DOTALL)
    if call is None:
        return False
    raw: str | None = call.group(2)
    options = literal_options("" if raw is None else raw)
    return (
        options is not None
        and options.keys() <= {"waitUntil", "timeout"}
        and browse_read("navigate", {"url": call.group(1)[1:-1]})
    )


def read_statement(statement: str) -> bool:
    if READ_ELEMENT.fullmatch(statement) is not None:
        return True
    call = CALL.fullmatch(statement)
    if call is None:
        return False
    method: str = call.group(1)
    arguments: str = call.group(2).strip()
    if method in READ_ARGUMENTS:
        return re.fullmatch(READ_ARGUMENTS[method], arguments) is not None
    match method:
        case "page.goto":
            return open_page(arguments)
        case "snapshot" | "page.screenshot":
            tool = method.removeprefix("page.")
        case _ if method.startswith("browse."):
            tool = method.removeprefix("browse.")
        case _:
            return False
    options = literal_options(arguments)
    return options is not None and browse_read(tool, options)


def reviewable(request: Record) -> bool:
    tool = request.get("tool_name")
    if tool == "apply_patch":
        return project_patch(request)
    if not isinstance(tool, str) or not tool.startswith("mcp__browse__"):
        return False
    name = tool.removeprefix("mcp__browse__")
    raw = request.get("tool_input")
    if not isinstance(raw, dict):
        return False
    args = cast("Record", raw)
    if name != "execute":
        return browse_read(name, args)
    code = args.get("code")
    if not isinstance(code, str) or not args.keys() <= {"code", "tab", "timeoutMs"}:
        return False
    return all(
        read_statement(part.strip())
        for part in code.strip().removesuffix(";").split(";")
    )


if __name__ == "__main__":
    try:
        sys.exit(0 if reviewable(record(parse_json(sys.stdin.buffer.read()))) else 1)
    except OSError, ValueError:
        sys.exit(1)
