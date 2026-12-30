from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from scripts.sync import threeway
from tests.lib.settings_mac import SettingsHome


def agreed(values: dict[str, int]) -> threeway.Sides[int]:
    return threeway.Sides(values, values)


class MergeTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(threeway, "takes_only", return_value=False))

    def test_a_ci_runner_takes_the_repos_values_and_carries_none_of_its_own(
        self,
    ) -> None:
        with mock.patch.object(threeway, "takes_only", return_value=True):
            merged = threeway.merge(
                agreed({"a": 1, "b": 2}), {"a": 5, "b": 2, "c": 7}, {"a": 1, "b": 3}
            )
        self.assertEqual(
            merged, threeway.Sides({"a": 1, "b": 3, "c": 7}, {"a": 1, "b": 3})
        )

    def test_no_base_takes_the_repos_values_and_keeps_what_only_this_mac_has(
        self,
    ) -> None:
        merged = threeway.merge(None, {"a": 1, "b": 9}, {"a": 2, "c": 3})
        self.assertEqual(
            merged, threeway.Sides({"a": 2, "b": 9, "c": 3}, {"a": 2, "b": 9, "c": 3})
        )

    def test_no_base_and_an_empty_repo_exports_the_live_machine(self) -> None:
        self.assertEqual(threeway.merge(None, {"a": 1}, {}), agreed({"a": 1}))

    def test_unchanged_sides_stay(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({"a": 1}), {"a": 1}, {"a": 1}), agreed({"a": 1})
        )

    def test_repo_change_is_applied(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({"a": 1}), {"a": 1}, {"a": 2}), agreed({"a": 2})
        )

    def test_live_change_reaches_the_repo(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({"a": 1}), {"a": 2}, {"a": 1}), agreed({"a": 2})
        )

    def test_when_both_moved_this_macs_newer_change_wins(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({"a": 1}), {"a": 2}, {"a": 3}), agreed({"a": 2})
        )

    def test_same_change_on_both_sides_agrees(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({"a": 1}), {"a": 5}, {"a": 5}), agreed({"a": 5})
        )

    def test_key_added_in_repo_arrives(self) -> None:
        self.assertEqual(threeway.merge(agreed({}), {}, {"a": 1}), agreed({"a": 1}))

    def test_key_added_live_reaches_the_repo(self) -> None:
        self.assertEqual(threeway.merge(agreed({}), {"a": 1}, {}), agreed({"a": 1}))

    def test_removal_requires_intact_agreement_and_a_complete_source(self) -> None:
        original = {"a": 1, "b": 2, "c": 3}
        fewer = {"b": 2, "c": 3}
        base = agreed(original)
        self.assertEqual(threeway.merge(base, original, fewer), agreed(fewer))
        self.assertEqual(threeway.merge(base, fewer, original), agreed(fewer))
        self.assertEqual(
            threeway.merge(base, original, fewer, can_remove=False),
            threeway.Sides(original, fewer),
        )
        sources: list[dict[str, int]] = [{}, {"c": 3}]
        for source in sources:
            self.assertEqual(
                threeway.merge(base, source, original), threeway.Sides(source, original)
            )
            self.assertEqual(
                threeway.merge(base, original, source), threeway.Sides(original, source)
            )
        for previous in ({"a": 4, "b": 2, "c": 3}, fewer):
            split = threeway.Sides(original, previous)
            self.assertEqual(
                threeway.merge(split, original, fewer), threeway.Sides(original, fewer)
            )

    def test_removing_a_list_member_is_a_change(self) -> None:
        full = {"shortcuts": ["one", "two"]}
        single = {"shortcuts": ["two"]}
        self.assertEqual(
            threeway.merge(threeway.Sides(full, full), full, single),
            threeway.Sides(single, single),
        )

    def test_newer_explicit_choice_survives_a_concurrent_removal(self) -> None:
        base = agreed({"a": 1, "b": 2})
        self.assertEqual(
            threeway.merge(base, {"b": 2}, {"a": 3, "b": 2}), agreed({"a": 3, "b": 2})
        )

    def test_a_key_the_repo_starts_carrying_takes_the_repos_value(self) -> None:
        self.assertEqual(
            threeway.merge(agreed({}), {"a": 1}, {"a": 2}), agreed({"a": 2})
        )

    def test_a_key_that_appears_here_while_the_repo_carried_it_is_a_change_made_here(
        self,
    ) -> None:
        base = threeway.Sides({}, {"a": 2})
        self.assertEqual(threeway.merge(base, {"a": 1}, {"a": 2}), agreed({"a": 1}))

    def test_a_difference_recorded_in_the_base_stays_until_a_side_changes(self) -> None:
        base = threeway.Sides({"mine": 1, "both": 1}, {"both": 2, "theirs": 3})
        live = {"mine": 1, "both": 1}
        repo = {"both": 2, "theirs": 3}
        self.assertEqual(threeway.merge(base, live, repo), threeway.Sides(live, repo))
        self.assertEqual(
            threeway.merge(base, {"mine": 4, "both": 1}, repo),
            threeway.Sides({"mine": 4, "both": 1}, {"mine": 4, "both": 2, "theirs": 3}),
        )
        self.assertEqual(
            threeway.merge(base, live, {"both": 5, "theirs": 3}),
            threeway.Sides({"mine": 1, "both": 5}, {"both": 5, "theirs": 3}),
        )

    def test_a_change_that_did_not_land_is_tried_again(self) -> None:
        targets = threeway.merge(agreed({"a": 1}), {"a": 1}, {"a": 2})
        base = targets.landed({"a": 1}, ["a"])
        self.assertEqual(base, agreed({"a": 1}))
        self.assertEqual(threeway.merge(base, {"a": 1}, {"a": 2}), agreed({"a": 2}))

    def test_nested_values_compare_by_content(self) -> None:
        base = {"a": {"type": "int", "value": 1}}
        local = {"a": {"type": "int", "value": 1}}
        repo = {"a": {"type": "int", "value": 2}}
        self.assertEqual(
            threeway.merge(threeway.Sides(base, base), local, repo),
            threeway.Sides(repo, repo),
        )

    def test_changes_lists_updates_and_removals(self) -> None:
        updates, removals = threeway.changes({"a": 1, "b": 2}, {"a": 9, "c": 3})
        self.assertEqual(updates, {"a": 9, "c": 3})
        self.assertEqual(removals, ["b"])


class BaseStoreTest(SettingsHome):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(setattr, threeway, "BASE_DIR", threeway.BASE_DIR)
        self.addCleanup(setattr, threeway, "LOG_PATH", threeway.LOG_PATH)
        threeway.BASE_DIR = Path(directory.name) / "bases"
        threeway.LOG_PATH = Path(directory.name) / "logs" / "sync.log"

    def test_missing_base_is_none(self) -> None:
        self.assertIsNone(threeway.load_base("nothing"))

    def test_base_round_trips_through_nested_names(self) -> None:
        threeway.save_base(
            "macos-defaults/com.apple.dock", threeway.Sides({"a": 1}, {"b": 2})
        )
        self.assertEqual(
            threeway.load_base("macos-defaults/com.apple.dock"),
            threeway.Sides({"a": 1}, {"b": 2}),
        )

    def test_a_base_without_both_sides_cannot_establish_agreement(self) -> None:
        threeway.BASE_DIR.mkdir(parents=True)
        threeway.base_path("dock").write_text('{"a": 1}')
        self.assertIsNone(threeway.load_base("dock"))

    def test_corrupt_base_is_none(self) -> None:
        threeway.BASE_DIR.mkdir(parents=True)
        threeway.base_path("broken").write_text("{")
        self.assertIsNone(threeway.load_base("broken"))

    def test_applied_changes_are_logged(self) -> None:
        threeway.log_applied(
            "macos-defaults",
            "com.apple.dock",
            {"autohide": {"type": "bool", "value": True}},
            ["tilesize"],
        )
        lines = threeway.LOG_PATH.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("macos-defaults com.apple.dock autohide = ", lines[0])
        self.assertTrue(lines[1].endswith("com.apple.dock tilesize removed"))
        json.loads(lines[0].split(" = ", 1)[1])

    def test_nothing_applied_writes_no_log(self) -> None:
        threeway.log_applied("macos-defaults", "com.apple.dock", {})
        self.assertFalse(threeway.LOG_PATH.exists())


@final
class WrittenListTest(SettingsHome):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder: Path = Path(directory.name)
        self.listed: Path = self.folder / "written"
        self.enterContext(
            mock.patch.object(threeway, "BASE_DIR", self.folder / "state")
        )

    def test_each_file_written_is_listed_by_its_absolute_path(self) -> None:
        with mock.patch.dict(os.environ, {"DOTFILES_SYNC_WRITTEN": str(self.listed)}):
            threeway.write_json(self.folder / "dock.json", {"autohide": True})
            threeway.record_written(self.folder / "languages.toml")
        self.assertEqual(
            self.listed.read_text().splitlines(),
            [str(self.folder / "dock.json"), str(self.folder / "languages.toml")],
        )

    def test_nothing_is_listed_outside_the_daily_sync(self) -> None:
        with mock.patch.dict(os.environ, clear=True):
            threeway.write_json(self.folder / "dock.json", {"autohide": True})
        self.assertFalse(self.listed.exists())


if __name__ == "__main__":
    unittest.main()
