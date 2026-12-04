from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, override
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable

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


class Script(Protocol):
    LOCK: Path
    COPIES: tuple[Copy, ...]
    Copy: Callable[[str, Path, Path, Callable[[str], object], Callable[[object], str] | None], Copy]

    def write_json(self, value: object, /) -> str: ...

    def parse_jsonc(self, text: str, /) -> object: ...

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


class AppSettingsTest(unittest.TestCase):
    root: Path
    repo: Path
    live: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.use("zed.json", script.parse_jsonc, None)
        for target, name, value in (
            (threeway, "BASE_DIR", self.root / "state"),
            (threeway, "LOG_PATH", self.root / "sync.log"),
            (script, "LOCK", self.root / "state" / "app-settings.lock"),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(mock.patch.dict(os.environ, {"DOTFILES_SYNC_WRITTEN": str(self.root / "written")}))

    def use(self, name: str, parse: Callable[[str], object], write: Callable[[object], str] | None) -> None:
        self.repo = self.root / "repo" / name
        self.live = self.root / "live" / name
        self.repo.parent.mkdir(exist_ok=True)
        self.live.parent.mkdir(exist_ok=True)
        patcher = mock.patch.object(script, "COPIES", (script.Copy("app", self.repo, self.live, parse, write),))
        patcher.start()
        self.addCleanup(patcher.stop)

    def sync(self, *arguments: str) -> str:
        said = io.StringIO()
        with mock.patch.object(sys, "argv", ["sync-app-settings.py", *arguments]), redirect_stdout(said):
            script.main()
        return said.getvalue()

    def agreed(self, text: str) -> None:
        self.repo.write_text(text)
        self.live.write_text(text)
        self.sync()

    def written(self) -> list[str]:
        listed = self.root / "written"
        return [line for line in listed.read_text().splitlines() if "/repo/" in line] if listed.exists() else []

    def test_the_switch_replaces_the_link_with_a_copy_of_the_repo_file(self) -> None:
        self.repo.write_text(ZED)
        self.live.symlink_to(self.repo)
        self.sync()
        self.assertFalse(self.live.is_symlink())
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED, ZED))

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
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, ZED.replace("false", "true")))
        self.sync()
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))

    def test_a_key_changed_on_both_sides_takes_the_repos_value_and_says_what_the_app_gave_up(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace('"light"', '"one"'))
        said = self.sync()
        self.assertEqual(said, 'app: theme: the app\'s "dark" gave way to the repo\'s "one"\n')
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED.replace('"light"', '"one"'),) * 2)

    def test_json_whose_texts_cannot_merge_is_written_out_with_both_changes(self) -> None:
        self.use("claude.json", json.loads, script.write_json)
        agreed = '{\n  "model": "opus",\n  "theme": "light",\n  "hooks": {\n    "Stop": []\n  }\n}\n'
        self.agreed(agreed)
        self.live.write_text(agreed.replace('"opus"', '"fable"').replace('  "hooks"', '  "verbose": true,\n  "hooks"'))
        self.repo.write_text(agreed.replace('"light"', '"dark"').replace("[]", '["chime"]'))
        self.assertEqual(self.sync(), "")
        both = '{\n  "model": "fable",\n  "theme": "dark",\n  "hooks": {\n    "Stop": [\n      "chime"\n    ]\n  },\n  "verbose": true\n}\n'
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (both, both))

    def test_commented_json_whose_texts_cannot_merge_takes_the_repos_and_says_what_the_app_gave_up(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace("14", "16"))
        said = self.sync()
        self.assertEqual(said, 'app: theme: the app\'s "dark" gave way to the repo\'s "light"\n')
        self.assertEqual(self.live.read_text(), ZED.replace("14", "16"))

    def test_toml_changes_on_both_sides_both_stay(self) -> None:
        self.use("grok.toml", tomllib.loads, None)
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
            self.assertIn("app: left both files as they are, since one does not parse", said)
            self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED.replace('"light"', '"dark"'), halfway))

    def test_a_second_run_writes_nothing(self) -> None:
        self.agreed(ZED)
        self.live.write_text(ZED.replace('"light"', '"dark"'))
        self.repo.write_text(ZED.replace("false", "true"))
        self.sync("--live-only")
        self.sync()
        files = [(path.stat().st_ino, path.stat().st_mtime_ns) for path in (self.live, self.repo)]
        log = (self.root / "sync.log").read_text()
        (self.root / "written").unlink()
        self.assertEqual(self.sync(), "")
        self.assertEqual(self.sync("--live-only"), "")
        self.assertEqual([(path.stat().st_ino, path.stat().st_mtime_ns) for path in (self.live, self.repo)], files)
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
        self.assertEqual((self.live.read_text(), self.repo.read_text()), (ZED.replace("14", "18"),) * 2)

    def test_an_apps_change_waits_through_live_only_runs_until_the_daily_sync_carries_it(self) -> None:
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
