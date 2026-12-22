from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, cast
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skill-audit.py"
module = ModuleType("skill_audit")
module.__file__ = str(SCRIPT)
SourceFileLoader("skill_audit", str(SCRIPT)).exec_module(module)

type Entry = object
entry_of = cast("Callable[[str, str, str, str], Entry]", vars(module)["Entry"])
frontmatter_fields = cast(
    "Callable[[str], dict[str, str]]", vars(module)["frontmatter_fields"]
)
was_used = cast("Callable[[Entry, set[str]], bool]", vars(module)["was_used"])
plugin_entries = cast("Callable[[], list[Entry]]", vars(module)["plugin_entries"])
recent_uses = cast("Callable[[int], set[str]]", vars(module)["recent_uses"])
duplicates = cast(
    "Callable[[list[Entry], float], dict[str, list[str]]]", vars(module)["duplicates"]
)


class SkillAuditTest(unittest.TestCase):
    def test_a_skill_only_a_person_can_start_costs_no_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, extra in (
                ("shown", ""),
                ("typed", "disable-model-invocation: true\n"),
            ):
                (root / "skills" / name).mkdir(parents=True)
                (root / "skills" / name / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: Does it\n{extra}---\n"
                )
            (root / "settings").write_text(
                json.dumps({"enabledPlugins": {"p@m": True}})
            )
            (root / "installed").write_text(
                json.dumps({"plugins": {"p@m": [{"installPath": str(root)}]}})
            )
            with mock.patch.multiple(
                module, SETTINGS=root / "settings", PLUGINS=root / "installed"
            ):
                self.assertEqual(
                    plugin_entries(),
                    [entry_of("p:shown", "plugin skill", "p", "Does it")],
                )

    def test_a_plugin_agent_that_ran_counts_as_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "recall.db"
            with sqlite3.connect(index) as database:
                _ = database.execute("create table sessions (session_id, timestamp)")
                _ = database.execute("create table messages_content (c0, c1, c2)")
                _ = database.execute(
                    "insert into sessions values ('s', ?)", (int(time.time() * 1000),)
                )
                _ = database.executemany(
                    "insert into messages_content values ('s', ?, ?)",
                    [
                        ("tool", "Agent: p:Reviewer\nCheck the diff\nLook at it"),
                        ("user", "Agent: p:quoted\nby a person"),
                    ],
                )
            with mock.patch.multiple(module, RECALL_DATABASE=index):
                self.assertEqual(recent_uses(30), {"p:reviewer"})

    def test_a_folded_description_reads_as_one_line(self) -> None:
        fields = frontmatter_fields(
            "---\nname: x\ndescription: >\n  First line\n  second line\n---\nbody"
        )
        self.assertEqual(fields["description"], "First line second line")

    def test_a_plugin_skill_counts_as_used_by_its_bare_or_full_name(self) -> None:
        entry = entry_of("coderabbit:autofix", "plugin skill", "coderabbit", "x")
        self.assertTrue(was_used(entry, {"autofix"}))
        self.assertTrue(was_used(entry, {"coderabbit:autofix"}))
        self.assertFalse(was_used(entry, {"review"}))

    def test_descriptions_sharing_most_words_are_duplicates(self) -> None:
        entries = [
            entry_of("a", "k", "", "Search past session transcripts"),
            entry_of("b", "k", "", "Search past session transcripts quickly"),
            entry_of("c", "k", "", "Deploy the website"),
        ]
        self.assertEqual(duplicates(entries, 0.6), {"a": ["b"], "b": ["a"]})


if __name__ == "__main__":
    unittest.main()
