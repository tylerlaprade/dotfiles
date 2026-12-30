from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import override
from unittest import mock

from tests.lib.settings_mac import SettingsHome, SettingsTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))
import private_settings
import threeway


class PrivateTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(threeway, "takes_only", return_value=False))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.root)}))
        self.enterContext(mock.patch.object(threeway, "BASE_DIR", self.root / "state"))
        self.folder = self.root / "private"
        self.path = self.root / private_settings.FILES["Discord"][0]
        self.path.parent.mkdir(parents=True)
        self.shared = self.folder / "Discord.json"

    def sync(self) -> None:
        private_settings.sync_store(
            "Discord", self.folder, lambda _: None, lambda *_: None
        )

    def test_no_dynamic_keys_or_unvalidated_strings(self) -> None:
        shortcut = '{"carbonKeyCode":40,"carbonModifiers":1280}'
        self.assertTrue(private_settings.valid_shortcut(shortcut))
        self.assertFalse(
            private_settings.valid_shortcut(
                '{"carbonKeyCode":"private","carbonKeyCode":40,"carbonModifiers":1280}'
            )
        )
        self.assertFalse(
            private_settings.valid_shortcut(
                '{"carbonKeyCode":40,"carbonModifiers":1280,"other":1}'
            )
        )
        for key, value in [
            ("theme", "unrecognized"),
            ("theme", "dark?token"),
            ("autoCompactEnabled", 1),
            ("unknown", True),
        ]:
            self.assertFalse(private_settings.valid("Avec", key, value))

    def test_first_difference_and_later_conflict_stay_split(self) -> None:
        key = "themeMode"

        def plan(
            live: str,
            shared: str,
            base: threeway.Sides[threeway.JSONValue] | None = None,
        ) -> threeway.Sides[threeway.JSONValue]:
            return private_settings.plan("Avec", {key: live}, {key: shared}, base)

        split = threeway.Sides[threeway.JSONValue]({key: "dark"}, {key: "light"})
        self.assertEqual(plan("dark", "light"), split)
        self.assertEqual(plan("dark", "light", split), split)
        changed = plan("system", "light", split)
        self.assertEqual(changed.repo, {key: "system"})
        self.assertEqual(
            plan("light", "system", plan("light", "light")).live, changed.live
        )
        self.assertEqual(plan("dark", "system", split).live, {key: "system"})
        agreed = plan("system", "system")
        self.assertEqual(plan("dark", "light", agreed), split)
        self.assertEqual(plan("system", "light", agreed).live, {key: "light"})
        self.assertEqual(plan("dark", "system", agreed).repo, {key: "dark"})

    def test_json_keeps_local_fields_and_waits_until_closed(self) -> None:
        self.path.write_text('{"private":"local","openH264Enabled":true}')
        self.sync()
        self.assertEqual(
            threeway.read_json_object(self.shared), {"openH264Enabled": True}
        )
        self.shared.write_text('{"openH264Enabled":false}')
        with mock.patch.object(
            private_settings.subprocess,
            "run",
            side_effect=[
                subprocess.CompletedProcess(["pgrep"], code) for code in (0, 1)
            ],
        ):
            self.sync()
            self.assertIn("true", self.path.read_text())
            self.sync()
        self.assertEqual(
            threeway.read_json_object(self.path),
            {"private": "local", "openH264Enabled": False},
        )
        self.assertTrue(any((threeway.BASE_DIR / "undo").glob("*.plist")))

    def test_service_does_not_block_the_opencode_client(self) -> None:
        path = self.root / ".config/opencode/cli.json"
        path.parent.mkdir(parents=True)
        self.folder.mkdir()
        file = self.folder / "OpenCode.json"
        file.write_text(
            '{"animations":true,"session.thinking":"show","diffs.wrap":"word"}'
        )

        def sync(pids: bytes) -> None:
            results = [
                subprocess.CompletedProcess(["pgrep"], 0, stdout=output)
                for output in (pids, b"10")
            ]
            with mock.patch.object(
                private_settings.subprocess, "run", side_effect=results
            ):
                private_settings.sync_store(
                    "OpenCode", self.folder, lambda _: None, lambda *_: None
                )

        sync(b"10 11")
        self.assertFalse(path.exists())
        sync(b"10")
        self.assertEqual(
            threeway.read_json_object(path),
            {
                "animations": True,
                "session": {"thinking": "show"},
                "diffs": {"wrap": "word"},
            },
        )

    def test_invalid_local_choice_cannot_be_overwritten_or_exported(self) -> None:
        self.folder.mkdir()
        self.shared.write_text('{"openH264Enabled":false}')
        self.path.write_text('{"openH264Enabled":"private"}')
        self.sync()
        self.assertIn("private", self.path.read_text())
        self.assertNotIn("private", self.shared.read_text())


class PrivateDefaultsTest(SettingsTest):
    def test_seed_one_mac_then_other_preserves_disagreements(self) -> None:
        domain = "com.apple.dt.Xcode"
        key = "DVTTextShowInvisibleCharacters"
        second = "DVTTextEnablePredictiveCompletion"
        paths = []
        for mac in (self.host, self.laptop):
            mac.install("Xcode", domain)
            repo = mac.home / "Code/dotfiles-private"
            (repo / ".git").mkdir(parents=True)
            paths.append(repo / "settings" / f"{domain}.json")
        self.host.set_live(domain, **{key: True, second: False, "ignored": "local"})
        self.host.sync()
        self.assertEqual(
            threeway.read_json_object(paths[0]), {key: True, second: False}
        )
        paths[1].parent.mkdir()
        paths[1].write_bytes(paths[0].read_bytes())
        self.laptop.set_live(domain, **{key: False, "ignored": "stay"})
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_live(domain), {key: False, second: False, "ignored": "stay"}
        )
        self.assertEqual(paths[1].read_bytes(), paths[0].read_bytes())
