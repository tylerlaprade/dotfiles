from __future__ import annotations

import json
import sys
import tomllib
import unittest
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "sync"))

from settings_text import MISSING, parse_jsonc, patch_json, patch_toml


def made(patched: str | None) -> str:
    if patched is None:
        raise AssertionError("the edit could not be made")
    return patched


def as_json(text: str | None) -> object:
    return cast("object", json.loads(made(text)))


ZED = """// Zed settings
{
  // The theme follows the system.
  "theme": { "mode": "system", "light": "One Light" },
  "buffer_font_size": 14, // points
  "url": "https://zed.dev // not a comment",
  "vim_mode": false,
}
"""
CLAUDE = '{\n  "model": "opus",\n  "permissions": {\n    "allow": []\n  },\n  "theme": "light"\n}\n'
GROK = """# Grok's settings
[ui]
theme = "auto"  # follows the system
yolo = false
items = [
  "status", # first
  "name",
]

[cli]
installer = "internal"
"""


class JsonTest(unittest.TestCase):
    def test_commented_json_parses_without_its_comments_and_trailing_commas(
        self,
    ) -> None:
        self.assertEqual(
            parse_jsonc(ZED),
            {
                "theme": {"mode": "system", "light": "One Light"},
                "buffer_font_size": 14,
                "url": "https://zed.dev // not a comment",
                "vim_mode": False,
            },
        )

    def test_a_changed_value_keeps_every_comment(self) -> None:
        patched = patch_json(
            ZED, {("buffer_font_size",): 16, ("theme", "light"): "Ayu"}
        )
        self.assertEqual(
            patched, ZED.replace("14", "16").replace('"One Light"', '"Ayu"')
        )

    def test_a_new_setting_follows_the_files_trailing_comma(self) -> None:
        patched = patch_json(ZED, {("tab_size",): 2})
        self.assertEqual(
            patched,
            ZED.replace('"vim_mode": false,', '"vim_mode": false,\n  "tab_size": 2,'),
        )

    def test_a_new_setting_in_strict_json_takes_a_comma_before_it(self) -> None:
        patched = patch_json(CLAUDE, {("verbose",): True})
        self.assertEqual(
            patched, CLAUDE.replace('"light"\n}', '"light",\n  "verbose": true\n}')
        )
        self.assertEqual(
            as_json(patched),
            {**cast("dict[str, object]", json.loads(CLAUDE)), "verbose": True},
        )

    def test_a_new_setting_under_a_missing_table_adds_the_table(self) -> None:
        patched = patch_json(CLAUDE, {("env", "DEBUG"): "1"})
        self.assertEqual(
            as_json(patched),
            {**cast("dict[str, object]", json.loads(CLAUDE)), "env": {"DEBUG": "1"}},
        )

    def test_removing_the_last_setting_of_strict_json_takes_its_comma_away(
        self,
    ) -> None:
        patched = patch_json(CLAUDE, {("theme",): MISSING})
        self.assertEqual(
            patched,
            '{\n  "model": "opus",\n  "permissions": {\n    "allow": []\n  }\n}\n',
        )

    def test_removing_a_setting_drops_its_line(self) -> None:
        patched = patch_json(ZED, {("vim_mode",): MISSING})
        self.assertEqual(patched, ZED.replace('  "vim_mode": false,\n', ""))

    def test_a_list_is_set_whole_at_its_indent(self) -> None:
        patched = patch_json(CLAUDE, {("permissions", "allow"): ["Bash(ls)"]})
        self.assertEqual(
            as_json(patched),
            {
                **cast("dict[str, object]", json.loads(CLAUDE)),
                "permissions": {"allow": ["Bash(ls)"]},
            },
        )
        self.assertIn('    "allow": [\n      "Bash(ls)"\n    ]', made(patched))


class TomlTest(unittest.TestCase):
    def test_a_changed_value_keeps_its_line_comment(self) -> None:
        patched = patch_toml(GROK, {("ui", "theme"): "dark"})
        self.assertEqual(patched, GROK.replace('"auto"', '"dark"'))

    def test_a_multi_line_list_is_set_whole(self) -> None:
        patched = patch_toml(GROK, {("ui", "items"): ["name"]})
        self.assertEqual(
            cast("dict[str, dict[str, object]]", tomllib.loads(made(patched)))["ui"][
                "items"
            ],
            ["name"],
        )
        self.assertIn("# Grok's settings", made(patched))

    def test_a_new_setting_goes_into_its_table(self) -> None:
        patched = patch_toml(GROK, {("cli", "channel"): "alpha"})
        self.assertEqual(patched, GROK + 'channel = "alpha"\n')

    def test_a_new_table_goes_at_the_end(self) -> None:
        patched = patch_toml(GROK, {("compat", "claude", "agents"): False})
        self.assertEqual(patched, GROK + "\n[compat.claude]\nagents = false\n")

    def test_removing_a_setting_drops_its_lines(self) -> None:
        patched = patch_toml(GROK, {("ui", "items"): MISSING})
        self.assertEqual(
            patched, GROK.replace('items = [\n  "status", # first\n  "name",\n]\n', "")
        )

    def test_a_multi_line_string_is_beyond_it(self) -> None:
        self.assertIsNone(
            patch_toml(GROK + 'notes = """\nkept\n"""\n', {("ui", "theme"): "dark"})
        )


if __name__ == "__main__":
    unittest.main()
