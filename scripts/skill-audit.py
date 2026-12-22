#!/opt/homebrew/bin/python3
"""Usage: skill-audit [--days N] [--similar RATIO]

Lists what Claude Code loads into every session's context as a name and a
description: the skills in ~/.claude/skills (the synced ones as anthropic-skills), and the skills, slash commands and
agents of each plugin that ~/.claude/settings.json enables. Each row gives the
description's length and a token estimate (four characters to a token), ranked
by that cost, with two flags. UNUSED means the recall index (~/.recall.db) shows
no Skill call, Agent call or slash command for it in the last N days (default 30).
DUPLICATE names another entry whose description shares at least RATIO of its
words (default 0.6). Skills in ~/.agents/skills load in Codex and Grok, not
Claude Code, so they are left out. Nothing is removed or disabled.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import cast

HOME = Path.home()
SETTINGS = HOME / ".claude" / "settings.json"
PLUGINS = HOME / ".claude" / "plugins" / "installed_plugins.json"
SKILLS = HOME / ".claude" / "skills"
RECALL_DATABASE = HOME / ".recall.db"
CHARACTERS_PER_TOKEN = 4
MILLISECONDS_PER_DAY = 86_400_000
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---", re.DOTALL)
COMMAND_NAME = re.compile(r"<command-name>/([^<\s]+)")
WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    owner: str
    description: str

    @property
    def tokens(self) -> int:
        return len(self.description) // CHARACTERS_PER_TOKEN


def frontmatter_fields(text: str) -> dict[str, str]:
    block = FRONTMATTER.match(text)
    if block is None:
        return {}
    fields: dict[str, str] = {}
    key = ""
    for line in block.group(1).splitlines():
        field = re.match(r"([A-Za-z_-]+):\s*(.*)", line)
        if field is not None and not line.startswith(" "):
            key = field.group(1)
            fields[key] = field.group(2).strip()
        elif key != "":
            fields[key] = f"{fields[key]} {line.strip()}"
    return {
        name: re.sub(r"^[>|][+-]?\s*", "", value).strip("\"' ")
        for name, value in fields.items()
    }


def entry_from(path: Path, kind: str, owner: str, fallback: str) -> Entry | None:
    fields = frontmatter_fields(path.read_text())
    description = fields.get("description")
    if description is None or fields.get("disable-model-invocation") == "true":
        return None
    name = fields.get("name", fallback)
    return Entry(f"{owner}:{name}" if owner != "" else name, kind, owner, description)


def plugin_entries() -> list[Entry]:
    settings = cast("dict[str, dict[str, bool]]", json.loads(SETTINGS.read_text()))
    enabled = {name for name, on in settings["enabledPlugins"].items() if on}
    installed = cast(
        "dict[str, list[dict[str, str]]]",
        cast("dict[str, object]", json.loads(PLUGINS.read_text()))["plugins"],
    )
    entries: list[Entry] = []
    for plugin in sorted(enabled & installed.keys()):
        owner = plugin.split("@")[0]
        root = Path(installed[plugin][0]["installPath"])
        for pattern, kind in (
            ("skills/*/SKILL.md", "plugin skill"),
            ("commands/*.md", "plugin command"),
            ("agents/*.md", "plugin agent"),
        ):
            for path in sorted(root.glob(pattern)):
                fallback = path.parent.name if path.name == "SKILL.md" else path.stem
                entry = entry_from(path, kind, owner, fallback)
                if entry is not None:
                    entries.append(entry)
    return entries


def user_entries() -> list[Entry]:
    entries = []
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        entry = entry_from(path, "user skill", "", path.parent.name)
        if entry is not None:
            entries.append(entry)
    for path in sorted(SKILLS.glob("synced/*/*/SKILL.md")):
        entry = entry_from(path, "synced skill", "anthropic-skills", path.parent.name)
        if entry is not None:
            entries.append(entry)
    return entries


def recent_uses(days: int) -> set[str]:
    since = int(time.time() * 1000) - days * MILLISECONDS_PER_DAY
    with sqlite3.connect(f"file:{RECALL_DATABASE}?mode=ro", uri=True) as database:
        rows = cast(
            "list[tuple[str, str]]",
            database.execute(
                """
            SELECT m.c1, m.c2 FROM messages_content m
            JOIN sessions s ON s.session_id = m.c0
            WHERE s.timestamp >= ? AND (m.c2 LIKE 'Skill: %' OR m.c2 LIKE 'Agent: %' OR m.c2 LIKE '%<command-name>/%')
            """,
                (since,),
            ).fetchall(),
        )
    used: set[str] = set()
    for role, text in rows:
        if role == "tool" and text.startswith("Skill: "):
            used.add(text.removeprefix("Skill: ").split()[0].lower())
        if role == "tool" and text.startswith("Agent: "):
            used.add(text.removeprefix("Agent: ").splitlines()[0].lower())
        used.update(match.group(1).lower() for match in COMMAND_NAME.finditer(text))
    return used


def was_used(entry: Entry, used: set[str]) -> bool:
    bare = entry.name.split(":", 1)[-1].lower()
    return entry.name.lower() in used or bare in used


def similarity(first: str, second: str) -> float:
    one, two = set(WORD.findall(first.lower())), set(WORD.findall(second.lower()))
    return len(one & two) / max(len(one | two), 1)


def duplicates(entries: list[Entry], ratio: float) -> dict[str, list[str]]:
    twins: dict[str, list[str]] = {}
    for index, entry in enumerate(entries):
        for other in entries[index + 1 :]:
            if similarity(entry.description, other.description) >= ratio:
                twins.setdefault(entry.name, []).append(other.name)
                twins.setdefault(other.name, []).append(entry.name)
    return twins


class Options(argparse.Namespace):
    days: int = 30
    similar: float = 0.6


def main() -> None:
    parser = argparse.ArgumentParser()
    _ = parser.add_argument("--days", type=int, default=30)
    _ = parser.add_argument("--similar", type=float, default=0.6)
    arguments = parser.parse_args(namespace=Options())
    entries = sorted(user_entries() + plugin_entries(), key=lambda entry: -entry.tokens)
    used = recent_uses(arguments.days)
    twins = duplicates(entries, arguments.similar)
    unused = [entry for entry in entries if not was_used(entry, used)]
    print(
        f"{len(entries)} entries, about {sum(entry.tokens for entry in entries)} tokens loaded per session start; "
        f"{len(unused)} unused in {arguments.days} days, worth about {sum(entry.tokens for entry in unused)} tokens"
    )
    for entry in entries:
        flags = [] if was_used(entry, used) else ["UNUSED"]
        if entry.name in twins:
            flags.append("DUPLICATE of " + ", ".join(twins[entry.name]))
        print(
            f"{entry.tokens:5d} tokens {len(entry.description):5d} chars  {entry.name} ({entry.kind})  {'; '.join(flags)}"
        )


if __name__ == "__main__":
    main()
