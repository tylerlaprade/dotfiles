from __future__ import annotations

import io
import json
import os
import plistlib
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Protocol, cast, override
from unittest import mock

from tests.lib.settings_mac import SettingsHome

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "sync" / "sync-app-settings.py"
ZED = """// Zed settings
{
  // The theme follows the system.
  "theme": "light",
  "buffer_font_size": 14,
  "vim_mode": false,
}
"""
GROK = """[ui]
theme = "auto"
compact_mode = true

[cli]
installer = "internal"
"""


class Copy(Protocol):
    live: Path


Patch = Callable[[str, dict[tuple[str, ...], object]], str | None]


class Script(Protocol):
    LOCK: Path
    GIVEN_UP: Path
    COPIES: tuple[Copy, ...]
    Copy: Callable[[str, Path, Path, Callable[[str], object], Patch], Copy]

    def parse_jsonc(self, text: str, /) -> object: ...

    def patch_json(
        self, text: str, changes: dict[tuple[str, ...], object], /
    ) -> str | None: ...

    def patch_toml(
        self, text: str, changes: dict[tuple[str, ...], object], /
    ) -> str | None: ...

    def replace_live(self, copy: Copy, text: str, read: str | None, /) -> bool: ...

    def main(self) -> None: ...


def load_script() -> Script:
    sys.path.insert(0, str(SCRIPT.parent))
    spec = spec_from_file_location("sync_app_settings", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Script", module)


script = load_script()
threeway = sys.modules["threeway"]


class AppSettingsTest(SettingsHome):
    root: Path
    repo: Path
    live: Path
    filed: mock.MagicMock

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.use("zed.json", script.parse_jsonc, script.patch_json)
        self.filed = self.enterContext(
            mock.patch.object(script, "file_to_ledger", return_value=True)
        )
        for target, name, value in (
            (threeway, "BASE_DIR", self.root / "state"),
            (threeway, "LOG_PATH", self.root / "sync.log"),
            (script, "LOCK", self.root / "state" / "app-settings.lock"),
            (script, "GIVEN_UP", self.root / "state" / "app-settings-given-up.json"),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(
            mock.patch.dict(
                os.environ, {"DOTFILES_SYNC_WRITTEN": str(self.root / "written")}
            )
        )
        self.enterContext(mock.patch.object(threeway, "takes_only", return_value=False))

    def use(self, name: str, parse: Callable[[str], object], patch: Patch) -> None:
        self.repo = Path.home() / "Code/dotfiles" / self.root.name / name
        self.live = self.root / "live" / name
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        self.live.parent.mkdir(exist_ok=True)
        patcher = mock.patch.object(
            script, "COPIES", (script.Copy("app", self.repo, self.live, parse, patch),)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def sync(self, *arguments: str) -> str:
        said = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["sync-app-settings.py", *arguments]),
            redirect_stdout(said),
        ):
            script.main()
        return said.getvalue()

    def test_antigravity_setup_includes_a_message_delivery_choice(self) -> None:
        settings = REPOSITORY / ".gemini/antigravity-cli/settings.json"
        values = cast("dict[str, object]", script.parse_jsonc(settings.read_text()))
        self.assertIn("queuedMessages", values)

    def test_antigravity_shows_usage_and_hides_background_sessions(self) -> None:
        settings = REPOSITORY / ".gemini/antigravity-cli/settings.json"
        values = cast("dict[str, object]", script.parse_jsonc(settings.read_text()))
        self.assertEqual(values["usageIndicators"], ["context", "quota", "reset"])
        self.assertIs(values["showHeadlessSessions"], False)

    def test_antigravity_steering_survives_another_macs_workspace_change(self) -> None:
        self.use("settings.json", json.loads, script.patch_json)
        initial = {"verbosity": "low"}
        self.agreed(json.dumps(initial))
        local = {**initial, "trustedWorkspaces": ["/project"]}
        self.live.write_text(json.dumps(local))
        with mock.patch.object(threeway, "BASE_DIR", self.root / "other-state"):
            other = self.root / "other.json"
            other.write_text(json.dumps(initial))
            copy = script.Copy("app", self.repo, other, json.loads, script.patch_json)
            with mock.patch.object(script, "COPIES", (copy,)):
                self.sync()
                steering = {**initial, "queuedMessages": "send-immediately"}
                other.write_text(json.dumps(steering))
                self.sync()
                self.assertEqual(script.parse_jsonc(self.repo.read_text()), steering)
        self.sync("--live-only")
        expected = {**local, "queuedMessages": "send-immediately"}
        self.assertEqual(script.parse_jsonc(self.live.read_text()), expected)
        self.sync()
        self.assertEqual(script.parse_jsonc(self.repo.read_text()), expected)

    def test_antigravity_receives_every_shared_rule_with_no_truncated_lines(
        self,
    ) -> None:
        repo = self.root / "repo"
        home = self.root / "home"
        settings = Path(".gemini/antigravity-cli/settings.json")
        shared = repo / ".agents/AGENTS.md"
        presentation = repo / ".gemini/antigravity-cli/presentation.md"
        first = home / ".gemini/GEMINI.md"
        second = home / ".gemini/config/AGENTS.md"
        shared.parent.mkdir(parents=True)
        presentation.parent.mkdir(parents=True)
        first.parent.mkdir(parents=True)
        first.symlink_to(shared)
        _ = presentation.write_bytes(
            (REPOSITORY / ".gemini/antigravity-cli/presentation.md").read_bytes()
        )
        _ = (repo / settings).write_text("{}")
        copy = script.Copy(
            "antigravity-settings",
            repo / settings,
            home / settings,
            json.loads,
            script.patch_json,
        )
        self.enterContext(mock.patch.object(script, "COPIES", (copy,)))
        for source, args in (
            ((REPOSITORY / ".agents/AGENTS.md").read_bytes(), ()),
            (("- " + "界" * 4600 + "\n  continued\n").encode() * 2, ("--live-only",)),
        ):
            _ = shared.write_bytes(source)
            _ = self.sync(*args)
            self.assertLessEqual(first.stat().st_size, 24_000)
            self.assertLessEqual(second.stat().st_size, 24_000)
            self.assertTrue(second.read_bytes().startswith(b"- "))
            self.assertEqual(
                first.read_bytes() + second.read_bytes(),
                source + b"\n" + presentation.read_bytes(),
            )
            self.assertEqual(shared.read_bytes(), source)
        before = (first.read_bytes(), second.read_bytes())
        _ = shared.write_bytes(b"- " + b"x" * 24_000 + b"\n- next\n")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            _ = self.sync()
        self.assertEqual((first.read_bytes(), second.read_bytes()), before)

    def agreed(self, text: str) -> None:
        self.repo.write_text(text)
        self.live.write_text(text)
        self.sync()

    def written(self) -> list[str]:
        listed = self.root / "written"
        return (
            [
                line
                for line in listed.read_text().splitlines()
                if Path(line).parent == self.repo.parent
            ]
            if listed.exists()
            else []
        )

    def test_muse_notices_are_local_even_with_an_old_repo_copy(self) -> None:
        self.enterContext(
            mock.patch.object(
                script,
                "COPIES",
                (
                    script.Copy(
                        "muse-settings",
                        self.repo,
                        self.live,
                        json.loads,
                        script.patch_json,
                    ),
                ),
            )
        )
        self.repo.write_text('{"tui":{"welcome_shown":true,"size":12}}')
        self.live.write_text('{"tui":{"foreign_context_notice_shown":true,"size":10}}')
        self.sync()
        self.assertNotIn("welcome_shown", self.live.read_text())
        self.assertNotIn("foreign_context_notice_shown", self.repo.read_text())
        self.assertIn("foreign_context_notice_shown", self.live.read_text())
        self.assertIn("12", self.live.read_text())
        self.live.unlink()
        self.sync()
        self.assertNotIn("welcome_shown", self.live.read_text())

    def test_a_single_removal_and_whole_list_edit_travel_both_ways(self) -> None:
        for source in (self.live, self.repo):
            with self.subTest(live=source == self.live):
                self.agreed('{"ui":{"a":1,"b":2},"items":[1,2],"extra":true}')
                source.write_text('{"ui":{"a":1},"items":[3],"extra":true}')
                for arguments in (("--live-only",), ("--live-only",), ()):
                    self.sync(*arguments)
                for target in (self.live, self.repo):
                    self.assertEqual(
                        script.parse_jsonc(target.read_text()),
                        {"ui": {"a": 1}, "items": [3], "extra": True},
                    )

    def test_initial_mismatch_empty_and_majority_loss_do_not_delete(self) -> None:
        self.live.write_text('{"a":1,"b":2}')
        self.repo.write_text('{"c":3,"d":4}')
        self.sync()
        for target in (self.live, self.repo):
            self.assertEqual(
                script.parse_jsonc(target.read_text()), {"a": 1, "b": 2, "c": 3, "d": 4}
            )
        for source in (self.live, self.repo):
            for partial in ("{}", '{"a":1}'):
                self.agreed('{"a":1,"b":2,"c":3,"d":4}')
                source.write_text(partial)
                other = self.repo if source == self.live else self.live
                for arguments in (("--live-only",), (), ()):
                    self.sync(*arguments)
                self.assertEqual(
                    script.parse_jsonc(other.read_text()),
                    {"a": 1, "b": 2, "c": 3, "d": 4},
                )

    def test_binding_additions_survive_a_concurrent_clear(self) -> None:
        self.use("bindings.json", json.loads, script.patch_json)
        self.enterContext(mock.patch.object(script, "KEYBINDINGS", script.COPIES[0]))
        self.agreed('[{"command":"a","key":"x"}]')
        self.live.write_text("[]")
        self.repo.write_text('[{"command":"a","key":"x"},{"command":"b","key":"y"}]')
        self.sync()
        self.assertEqual(
            script.parse_jsonc(self.live.read_text()), [{"command": "b", "key": "y"}]
        )
        self.assertEqual(
            len(cast("list[object]", script.parse_jsonc(self.repo.read_text()))), 2
        )

    def test_equivalent_bindings_do_not_swap_formatting(self) -> None:
        self.use("bindings.json", json.loads, script.patch_json)
        self.enterContext(mock.patch.object(script, "KEYBINDINGS", script.COPIES[0]))
        self.live.write_text("[]")
        self.repo.write_text("[]\n")
        self.sync()
        self.assertEqual((self.live.read_text(), self.repo.read_text()), ("[]", "[]\n"))

    def test_concurrent_rebindings_replace_the_right_commands(self) -> None:
        self.use("bindings.json", json.loads, script.patch_json)
        self.enterContext(mock.patch.object(script, "KEYBINDINGS", script.COPIES[0]))
        original = '[{"command":"a","key":"x"},{"command":"b","key":"y"}]'
        self.agreed(original)
        self.live.write_text(original.replace('"x"', '"z"'))
        self.repo.write_text(original.replace('"y"', '"w"'))
        self.sync()
        for target in (self.live, self.repo):
            self.assertEqual(
                script.parse_jsonc(target.read_text()),
                [{"command": "a", "key": "z"}, {"command": "b", "key": "w"}],
            )

    def test_only_live_writes_have_private_preimages_and_expected_bytes(self) -> None:
        self.repo.write_text(ZED)
        self.sync()
        self.live.write_text(ZED.replace("14", "15"))
        self.repo.write_text(ZED.replace("false", "true"))
        self.sync()
        records = [
            cast("dict[str, object]", plistlib.loads(path.read_bytes()))
            for path in sorted((self.root / "state/undo").glob("*.plist"))
        ]
        self.assertEqual(len(records), 2)
        self.assertFalse(records[0]["present"])
        self.assertEqual(records[0]["after"], ZED.encode())
        self.assertEqual(records[1]["kind"], "file")
        self.assertEqual(records[1]["target"], str(self.live))
        self.assertEqual(records[1]["before"], ZED.replace("14", "15").encode())
        self.assertEqual(records[1]["after"], self.live.read_bytes())

    def test_failed_backup_prevents_a_write_and_a_base_advance(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace("14", "15"))
        with (
            mock.patch.object(threeway, "backup_file", side_effect=PermissionError),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            self.sync()
        self.assertEqual(self.repo.read_text(), ZED)
        self.sync()
        self.assertEqual(self.repo.read_text(), self.live.read_text())

    def test_a_repo_edit_during_backup_wins_over_the_stale_write(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace("14", "15"))
        changed = ZED.replace("false", "true")

        def edit(path: Path, _after: bytes) -> None:
            path.write_text(changed)

        with (
            mock.patch.object(threeway, "backup_file", side_effect=edit),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            self.sync()
        self.assertEqual(self.repo.read_text(), changed)
        self.sync()
        self.assertEqual(self.live.read_text(), changed.replace("14", "15"))

    def test_missing_repo_and_unreadable_live_store_leave_the_other_side_alone(
        self,
    ) -> None:
        self.live.write_text(ZED)
        self.sync()
        self.assertEqual(self.live.read_text(), ZED)
        self.assertFalse(self.repo.exists())
        self.repo.write_text(ZED)
        self.live.write_bytes(bytes([255]))
        self.sync()
        self.assertEqual(self.live.read_bytes(), bytes([255]))
        self.assertEqual(self.repo.read_text(), ZED)

    def test_first_bindings_publish_has_a_base_and_uses_git_history(self) -> None:
        self.use("bindings.json", json.loads, script.patch_json)
        self.enterContext(mock.patch.object(script, "KEYBINDINGS", script.COPIES[0]))
        self.live.write_text('[{"command":"a","key":"x"}]')
        self.sync()
        self.assertEqual(self.repo.read_text(), self.live.read_text())
        self.assertFalse((self.root / "state/undo").exists())
        published = self.repo.read_bytes()
        self.live.write_text("[]")
        self.sync()
        self.assertEqual(self.live.read_text(), "[]")
        self.assertEqual(self.repo.read_bytes(), published)

    def test_a_link_stays_until_undo_can_restore_links(self) -> None:
        self.repo.write_text(ZED)
        self.live.symlink_to(self.repo)
        self.sync()
        self.assertTrue(self.live.is_symlink())
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED, ZED))

    def test_a_ci_runner_takes_the_repo_file_and_carries_none_of_its_apps_changes(
        self,
    ) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        with mock.patch.object(threeway, "takes_only", return_value=True):
            self.assertEqual(self.sync(), "")
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED, ZED))
        self.assertEqual(self.written(), [])

    def test_an_apps_change_reaches_the_repo_with_its_comments(self) -> None:
        self.agreed(ZED)
        changed = ZED.replace('"light"', '"dark"')
        self.live.write_text(changed)
        self.assertEqual(self.sync(), "")
        self.assertEqual(self.repo.read_text(), changed)
        self.assertEqual(self.written(), [str(self.repo)])

    def test_a_sessions_edit_reaches_only_the_live_copy_when_run_for_it(self) -> None:
        self.agreed(ZED)
        edited = ZED.replace("14", "16")
        self.repo.write_text(edited)
        before = self.live.stat().st_ino
        self.sync("--live-only")
        self.assertEqual(self.live.read_text(), edited)
        self.assertNotEqual(self.live.stat().st_ino, before)
        self.assertEqual(self.written(), [])

    def test_changes_to_different_keys_on_both_sides_both_stay(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace("false", "true"))
        self.sync("--live-only")
        both = ZED.replace('"light"', '"dark"').replace("false", "true")
        self.assertEqual(
            (self.live.read_text(), self.repo.read_text()),
            (both, ZED.replace("false", "true")),
        )
        self.sync()
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))

    def test_a_key_changed_on_both_sides_takes_the_repos_value_and_says_what_the_app_gave_up(
        self,
    ) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace('"light"', '"one"'))
        said = self.sync()
        given_up = "theme: the repo's change won"
        self.assertEqual(said, f"app: {given_up}\n")
        self.assertEqual(
            (self.live.read_text(), self.repo.read_text()),
            (ZED.replace('"light"', '"one"'),) * 2,
        )
        self.assertEqual(cast("list[str]", self.filed.call_args.args[1]), [given_up])
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.sync()
        self.filed.assert_called_once()

    def test_json_whose_texts_cannot_merge_keeps_both_changes_in_its_formatting(
        self,
    ) -> None:
        self.use("claude.json", json.loads, script.patch_json)
        agreed = '{\n  "model": "opus",\n  "theme": "light",\n  "hooks": {\n    "Stop": []\n  }\n}\n'
        self.agreed(agreed)
        self.live.write_text(
            agreed.replace('"opus"', '"fable"').replace(
                '  "hooks"', '  "verbose": true,\n  "hooks"'
            )
        )
        self.repo.write_text(
            agreed.replace('"light"', '"dark"').replace("[]", '["chime"]')
        )
        self.assertEqual(self.sync(), "")
        both = '{\n  "model": "fable",\n  "theme": "dark",\n  "hooks": {\n    "Stop": ["chime"]\n  },\n  "verbose": true\n}\n'
        self.assertEqual(self.repo.read_text(), both)
        self.assertEqual(
            script.parse_jsonc(self.live.read_text()), script.parse_jsonc(both)
        )
        self.assertLess(
            self.live.read_text().index("verbose"), self.live.read_text().index("hooks")
        )

    def test_an_apps_change_beside_a_sessions_edit_in_commented_json_both_stay(
        self,
    ) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace("14", "16"))
        self.assertEqual(self.sync(), "")
        both = ZED.replace('"light"', '"dark"').replace("14", "16")
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))
        self.filed.assert_not_called()

    def test_an_apps_change_beside_a_sessions_edit_in_toml_both_stay_with_their_comments(
        self,
    ) -> None:
        self.use("grok.toml", tomllib.loads, script.patch_toml)
        commented = GROK.replace(
            'theme = "auto"', 'theme = "auto"  # follows the system'
        )
        self.agreed(commented)
        self.live.write_text(commented.replace('"auto"', '"dark"'))
        self.repo.write_text(
            commented.replace("compact_mode = true", "compact_mode = false")
        )
        self.assertEqual(self.sync(), "")
        both = commented.replace('"auto"', '"dark"').replace(
            "compact_mode = true", "compact_mode = false"
        )
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))

    def test_an_unpatchable_file_keeps_each_sides_changes(
        self,
    ) -> None:
        self.use("grok.toml", tomllib.loads, script.patch_toml)
        noted = GROK + 'notes = """\nkept\n"""\n'
        self.agreed(noted)
        self.live.write_text(noted.replace('"auto"', '"dark"'))
        self.repo.write_text(
            noted.replace("compact_mode = true", "compact_mode = false")
        )
        said = self.sync()
        self.assertIn("leaving them unchanged", said)
        self.assertEqual(self.live.read_text(), noted.replace('"auto"', '"dark"'))
        self.assertEqual(
            self.repo.read_text(),
            noted.replace("compact_mode = true", "compact_mode = false"),
        )
        self.filed.assert_not_called()

    def test_toml_changes_on_both_sides_both_stay(self) -> None:
        self.use("grok.toml", tomllib.loads, script.patch_toml)
        self.agreed(GROK)
        self.live.write_text(GROK.replace('"auto"', '"dark"'))
        self.repo.write_text(GROK.replace('"internal"', '"brew"'))
        self.sync()
        both = GROK.replace('"auto"', '"dark"').replace('"internal"', '"brew"')
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))

    def test_a_file_that_does_not_parse_leaves_both_alone(self) -> None:
        self.agreed(ZED)
        halfway = ZED.replace('"vim_mode": false,', '"vim_mode": ')
        self.repo.write_text(halfway)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        for arguments in ((), ("--live-only",)):
            said = self.sync(*arguments)
            self.assertIn(
                "app: left both files as they are, since one does not parse", said
            )
            self.assertEqual(
                (self.live.read_text(), self.repo.read_text()),
                (ZED.replace('"light"', '"dark"'), halfway),
            )

    def test_a_second_run_writes_nothing(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace("false", "true"))
        self.sync("--live-only")
        self.sync()
        files = [
            (path.stat().st_ino, path.stat().st_mtime_ns)
            for path in (self.live, self.repo)
        ]
        log = (self.root / "sync.log").read_text()
        (self.root / "written").unlink()
        self.assertEqual(self.sync(), "")
        self.assertEqual(self.sync("--live-only"), "")
        self.assertEqual(
            [
                (path.stat().st_ino, path.stat().st_mtime_ns)
                for path in (self.live, self.repo)
            ],
            files,
        )
        self.assertEqual((self.root / "sync.log").read_text(), log)
        self.assertEqual(self.written(), [])

    def test_a_session_undoing_its_edit_undoes_it_in_the_live_copy(self) -> None:
        self.agreed(ZED)
        self.repo.write_text(ZED.replace("14", "16"))
        self.sync("--live-only")
        self.repo.write_text(ZED)
        self.sync("--live-only")
        self.assertEqual(self.live.read_text(), ZED)

    def test_an_apps_change_after_a_sessions_edit_reached_it_stays(self) -> None:
        self.agreed(ZED)
        self.repo.write_text(ZED.replace("14", "16"))
        self.sync("--live-only")
        self.live.write_text(ZED.replace("14", "18"))
        self.sync("--live-only")
        self.assertEqual(self.live.read_text(), ZED.replace("14", "18"))
        self.assertEqual(self.sync(), "")
        self.assertEqual(
            (self.live.read_text(), self.repo.read_text()),
            (ZED.replace("14", "18"),) * 2,
        )

    def test_an_apps_change_waits_through_live_only_runs_until_the_daily_sync_carries_it(
        self,
    ) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace("false", "true"))
        self.repo.write_text(ZED.replace('"light"', '"one"'))
        self.sync("--live-only")
        self.repo.write_text(ZED.replace('"light"', '"two"'))
        self.sync("--live-only")
        both = ZED.replace("false", "true").replace('"light"', '"two"')
        self.assertEqual(self.live.read_text(), both)
        self.assertEqual(self.sync(), "")
        self.assertEqual(self.repo.read_text(), both)

    def test_a_live_copy_its_app_wrote_since_it_was_read_is_kept(self) -> None:
        self.agreed(ZED)
        self.live.write_text("written by the app")
        self.assertFalse(script.replace_live(script.COPIES[0], "merged", ZED))
        self.assertEqual(self.live.read_text(), "written by the app")


if __name__ == "__main__":
    unittest.main()
