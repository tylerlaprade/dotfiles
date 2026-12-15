"""Reads settings files as text and changes single settings in that text, so comments and formatting stay.

A change maps a setting's path of keys to its new value, or to MISSING to remove it. Each edit returns the new text,
or None when this module cannot make it in that text, such as a setting inside a TOML array of tables. Callers check
the result by parsing it, so an edit that came out wrong is never written.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import cast

KeyPath = tuple[str, ...]
MISSING = object()
PUNCTUATION = "{}[]:,"


def parse_jsonc(text: str) -> object:
    """Parses JSON with comments and trailing commas, as Zed writes it."""
    found = tokens(text)
    kept = [
        text[start:end]
        for index, (kind, start, end) in enumerate(found)
        if not (kind == "," and index + 1 < len(found) and found[index + 1][0] in "}]")
    ]
    return json.loads(" ".join(kept))


def tokens(text: str) -> list[tuple[str, int, int]]:
    """JSON's tokens with their spans, skipping whitespace and comments."""
    found: list[tuple[str, int, int]] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = len(text) if end == -1 else end
        elif text.startswith("/*", index):
            index = text.index("*/", index) + 2
        elif char == '"':
            end = index + 1
            while text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            found.append(("string", index, end + 1))
            index = end + 1
        elif char in PUNCTUATION:
            found.append((char, index, index + 1))
            index += 1
        else:
            end = index
            while (
                end < len(text)
                and not text[end].isspace()
                and text[end] not in PUNCTUATION
                and text[end] != '"'
            ):
                end += 1
            found.append(("literal", index, end))
            index = end
    return found


@dataclass
class Member:
    key: str
    start: int
    value: Node
    comma_end: int | None = None


@dataclass
class Node:
    start: int
    end: int
    members: list[Member] | None = None
    children: dict[str, Member] = field(default_factory=dict)


class JsonParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.found = tokens(text)
        self.at = 0

    def take(self, kind: str | None = None) -> tuple[str, int, int]:
        token = self.found[self.at]
        if kind is not None and token[0] != kind:
            raise ValueError(f"expected {kind} at {token[1]}")
        self.at += 1
        return token

    def peek(self) -> str:
        return self.found[self.at][0]

    def value(self) -> Node:
        kind, start, end = self.take()
        if kind == "{":
            return self.table(start)
        if kind == "[":
            while self.peek() != "]":
                self.value()
                if self.peek() == ",":
                    self.take(",")
            return Node(start, self.take("]")[2])
        if kind in {"string", "literal"}:
            return Node(start, end)
        raise ValueError(f"unexpected {kind} at {start}")

    def table(self, start: int) -> Node:
        members: list[Member] = []
        while self.peek() != "}":
            _, key_start, key_end = self.take("string")
            self.take(":")
            member = Member(
                cast("str", json.loads(self.text[key_start:key_end])),
                key_start,
                self.value(),
            )
            if self.peek() == ",":
                member.comma_end = self.take(",")[2]
            members.append(member)
        end = self.take("}")[2]
        return Node(start, end, members, {member.key: member for member in members})


def line_start(text: str, index: int) -> int:
    return text.rfind("\n", 0, index) + 1


def indent_at(text: str, index: int) -> str:
    start = line_start(text, index)
    return text[
        start : start + len(text[start:index]) - len(text[start:index].lstrip())
    ]


def rendered_json(value: object, indent: str) -> str:
    return json.dumps(value, indent=2).replace("\n", "\n" + indent)


def nested(path: KeyPath, value: object) -> object:
    wrapped = value
    for key in reversed(path):
        table: dict[str, object] = {key: wrapped}
        wrapped = table
    return wrapped


def edit_json(text: str, path: KeyPath, value: object) -> str | None:
    root = JsonParser(text).value()
    table, depth = root, 0
    while (
        depth < len(path) - 1
        and table.members is not None
        and path[depth] in table.children
    ):
        table = table.children[path[depth]].value
        depth += 1
    if table.members is None:
        return None
    member = table.children.get(path[depth])
    if member is not None and depth == len(path) - 1:
        if value is MISSING:
            return removed_member(text, table, member)
        return (
            text[: member.value.start]
            + rendered_json(value, indent_at(text, member.start))
            + text[member.value.end :]
        )
    if value is MISSING:
        return text
    return added_member(text, table, path[depth], nested(path[depth + 1 :], value))


def added_member(text: str, table: Node, key: str, value: object) -> str:
    members = table.members if table.members is not None else []
    if len(members) == 0:
        indent = indent_at(text, table.start) + "  "
        inserted = f"\n{indent}{json.dumps(key)}: {rendered_json(value, indent)}\n{indent_at(text, table.start)}"
        return text[: table.start + 1] + inserted + text[table.end - 1 :]
    last = members[-1]
    indent = indent_at(text, last.start)
    entry = f"{json.dumps(key)}: {rendered_json(value, indent)}"
    if last.comma_end is not None:
        return text[: last.comma_end] + f"\n{indent}{entry}," + text[last.comma_end :]
    return text[: last.value.end] + f",\n{indent}{entry}" + text[last.value.end :]


def removed_member(text: str, table: Node, member: Member) -> str:
    members = table.members if table.members is not None else []
    start = member.start
    end = member.comma_end if member.comma_end is not None else member.value.end
    if text[line_start(text, start) : start].strip() == "":
        start = line_start(text, start)
        next_line = text.find("\n", end)
        if text[end : len(text) if next_line == -1 else next_line].strip() == "":
            end = len(text) if next_line == -1 else next_line + 1
    position = members.index(member)
    if member is members[-1] and member.comma_end is None and position > 0:
        earlier = members[position - 1]
        if earlier.comma_end is not None:
            return (
                text[: earlier.comma_end - 1]
                + text[earlier.comma_end : start]
                + text[end:]
            )
    return text[:start] + text[end:]


def patch_json(text: str, changes: dict[KeyPath, object]) -> str | None:
    """Changes each setting in JSON, with or without comments, in place."""
    for path, value in sorted(changes.items()):
        if len(path) == 0:
            return None
        edited = edit_json(text, path, value)
        if edited is None:
            return None
        text = edited
    return text


BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
TOML_HEADER = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")
TOML_KEY = re.compile(r"^(\s*)([A-Za-z0-9_-]+)\s*=\s*")


def toml_key(key: str) -> str:
    return key if BARE_KEY.match(key) is not None else json.dumps(key)


def rendered_toml(value: object) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | str):
        return json.dumps(value)
    if isinstance(value, list):
        parts = [rendered_toml(item) for item in cast("list[object]", value)]
        return (
            None if None in parts else "[" + ", ".join(cast("list[str]", parts)) + "]"
        )
    if isinstance(value, dict):
        table = cast("dict[str, object]", value)
        parts = [(toml_key(key), rendered_toml(item)) for key, item in table.items()]
        if any(part is None for _, part in parts):
            return None
        return (
            "{ " + ", ".join(f"{key} = {part}" for key, part in parts) + " }"
            if len(parts) > 0
            else "{}"
        )
    return None


@dataclass
class Scan:
    depth: int = 0
    quote: str = ""


def scanned_to(text: str, column: int, scan: Scan) -> int | None:
    """Scans a line from column, and returns where the value ends on it, its end when the value goes on to the next
    line, or None at a multi-line string."""
    while column < len(text):
        char = text[column]
        if scan.quote != "":
            if char == "\\" and scan.quote == '"':
                column += 1
            elif char == scan.quote:
                scan.quote = ""
        elif text.startswith(('"""', "'''"), column):
            return None
        elif char in "\"'":
            scan.quote = char
        elif char in "[{":
            scan.depth += 1
        elif char in "]}":
            scan.depth -= 1
        elif char == "#" or (scan.depth == 0 and char.isspace()):
            break
        column += 1
    return column


def value_end(lines: list[str], first: int, start: int) -> tuple[int, int] | None:
    """The line and column where the value starting at lines[first][start:] ends, or None for a multi-line string."""
    scan = Scan()
    line, column = first, start
    while line < len(lines):
        end = scanned_to(lines[line], column, scan)
        if end is None:
            return None
        if scan.depth == 0 and scan.quote == "":
            return line, end
        line, column = line + 1, 0
    return None


@dataclass
class TomlEntry:
    table: KeyPath | None
    key: str
    first: int
    last: int
    value_start: int
    value_stop: int


def toml_entries(lines: list[str]) -> tuple[list[TomlEntry], dict[KeyPath, int]] | None:
    """Each key's lines and its value's columns, and the line each table's header is on."""
    entries: list[TomlEntry] = []
    headers: dict[KeyPath, int] = {}
    table: KeyPath | None = ()
    line = 0
    while line < len(lines):
        header = TOML_HEADER.match(lines[line])
        key = TOML_KEY.match(lines[line])
        if lines[line].lstrip().startswith("[["):
            table = None
        elif header is not None:
            parts = [part.strip() for part in header.group(1).split(".")]
            table = (
                tuple(parts)
                if all(BARE_KEY.match(part) is not None for part in parts)
                else None
            )
            if table is not None:
                headers[table] = line
        elif key is not None:
            ends = value_end(lines, line, key.end())
            if ends is None:
                return None
            entries.append(
                TomlEntry(table, key.group(2), line, ends[0], key.end(), ends[1])
            )
            line = ends[0]
        line += 1
    return entries, headers


def edit_toml(text: str, path: KeyPath, value: object) -> str | None:
    lines = text.split("\n")
    found = toml_entries(lines)
    rendered = None if value is MISSING else rendered_toml(value)
    if found is None or (value is not MISSING and rendered is None) or len(path) == 0:
        return None
    entries, headers = found
    table, key = path[:-1], path[-1]
    match = next(
        (entry for entry in entries if entry.table == table and entry.key == key), None
    )
    if match is not None and value is MISSING:
        return "\n".join(lines[: match.first] + lines[match.last + 1 :])
    if match is not None:
        start, end = lines[match.first], lines[match.last]
        lines[match.first : match.last + 1] = [
            start[: match.value_start] + f"{rendered}" + end[match.value_stop :]
        ]
        return "\n".join(lines)
    if value is MISSING:
        return text
    entry_line = f"{toml_key(key)} = {rendered}"
    in_table = [entry.last for entry in entries if entry.table == table]
    if len(in_table) > 0:
        lines.insert(max(in_table) + 1, entry_line)
    elif table in headers:
        lines.insert(headers[table] + 1, entry_line)
    elif len(table) == 0:
        lines.insert(0, entry_line)
    else:
        ends_with_newline = lines[-1] == ""
        body = lines[:-1] if ends_with_newline else lines
        header = "[" + ".".join(toml_key(part) for part in table) + "]"
        lines = [*body, "", header, entry_line, *([""] if ends_with_newline else [])]
    return "\n".join(lines)


def patch_toml(text: str, changes: dict[KeyPath, object]) -> str | None:
    """Changes each setting in TOML in place, keeping every comment."""
    for path, value in sorted(changes.items()):
        edited = edit_toml(text, path, value)
        if edited is None:
            return None
        text = edited
    return text
