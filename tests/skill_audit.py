from __future__ import annotations

import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, cast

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
duplicates = cast(
    "Callable[[list[Entry], float], dict[str, list[str]]]", vars(module)["duplicates"]
)


class SkillAuditTest(unittest.TestCase):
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
