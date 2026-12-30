from __future__ import annotations

import json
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
        self.enterContext(
            mock.patch.object(threeway, "machine_role", return_value="personal")
        )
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

    def test_receipt_separates_empty_unreadable_absent_and_ignored_without_values(
        self,
    ) -> None:
        (self.root / "Code/dotfiles-private/.git").mkdir(parents=True)

        def read(domain: str) -> dict[str, object] | None:
            if domain == "com.apple.mail":
                return {}
            if domain == "com.apple.Notes":
                return None
            if domain == "com.apple.FontBook":
                raise PermissionError("private filename")
            return {"ignored": "private"}

        installed = frozenset(
            {
                "com.apple.mail",
                "com.apple.Notes",
                "com.apple.FontBook",
                "com.apple.Safari",
            }
        )
        private_settings.sync(read, lambda *_: None, installed, monthly=True)
        path = threeway.base_path("monthly-status")
        status = threeway.read_json_object(path)
        if status is None:
            self.fail("Missing per-app receipt")
        self.assertEqual(status["com.apple.mail"], "empty or protected domain")
        self.assertEqual(status["com.apple.Notes"], "defaults export failed")
        self.assertEqual(status["com.apple.FontBook"], "PermissionError")
        self.assertEqual(status["com.apple.Safari"], "no approved keys present")
        self.assertEqual(status["com.apple.MobileSMS"], "app not found")
        self.assertNotIn("private filename", path.read_text())
        self.assertNotIn("ignored", path.read_text())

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
    def test_monthly_run_only_writes_listed_protected_settings_and_reports_keys(
        self,
    ) -> None:
        domain = "com.apple.mail"
        self.host.install("Mail", domain)
        private = self.host.home / "Code/dotfiles-private"
        (private / ".git").mkdir(parents=True)
        (private / "settings").mkdir()
        key = "ShowCcHeader"
        (private / "settings/com.apple.mail.json").write_text(json.dumps({key: True}))
        self.host.set_live(domain, other="sensitive")
        self.host.set_live("com.example.app", size="old")
        self.host.set_repo("com.example.app", size="new")
        output = self.host.sync("sync-macos-defaults.py", "--monthly")
        self.assertEqual(self.host.get_live(domain), {key: True, "other": "sensitive"})
        self.assertEqual(self.host.get_live("com.example.app"), {"size": "old"})
        self.assertEqual(output.strip(), f"{domain}  applied  {key}")
        self.assertNotIn(key, self.host.sync("sync-macos-defaults.py", "--monthly"))
        self.assertEqual(
            len(
                list(
                    (self.host.home / ".local/state/dotfiles-sync/undo").glob("*.plist")
                )
            ),
            1,
        )
        self.assertFalse((self.host.live / "restarted").exists())

    def test_listed_empty_domain_waits_and_reports_the_missing_setting(self) -> None:
        domain = "com.apple.AddressBook"
        key = "ABTextSizeIncrement"
        self.host.install("Contacts", domain)
        private = self.host.home / "Code/dotfiles-private"
        (private / ".git").mkdir(parents=True)
        (private / "settings").mkdir()
        path = private / "settings" / f"{domain}.json"
        path.write_text(json.dumps({key: 2}))
        self.host.set_live(domain)
        output = self.host.sync("sync-macos-defaults.py", "--monthly")
        self.assertIn(f"{domain}  empty or protected domain  {key}", output)
        self.assertEqual(self.host.get_live(domain), {})
        self.assertEqual(threeway.read_json_object(path), {key: 2})
        self.assertFalse((self.host.home / ".local/state/dotfiles-sync/undo").exists())

    def test_only_the_agent_mac_skips_the_unreadable_contacts_setting(self) -> None:
        domain = "com.apple.AddressBook"
        key = "ABTextSizeIncrement"
        for mac in (self.host, self.laptop):
            mac.install("Contacts", domain)
            private = mac.home / "Code/dotfiles-private"
            (private / ".git").mkdir(parents=True)
            (mac.repo / "scripts/setup/app-settings.conf").write_text(
                f"local agent/{domain} {key} unavailable\n"
            )
            mac.set_live(domain, **{key: 1})
            mac.sync("sync-macos-defaults.py", "--monthly")
            self.assertEqual(
                (private / "settings" / f"{domain}.json").exists(), mac is self.laptop
            )
            self.assertEqual(mac.get_live(domain), {key: 1})

    def test_monthly_round_trip_filters_and_preserves_conflicting_first_choices(
        self,
    ) -> None:
        domain = "com.apple.FontBook"
        key = "showKeyboardLanguages"
        paths = []
        for mac in (self.host, self.laptop):
            mac.install("Font Book", domain)
            private = mac.home / "Code/dotfiles-private"
            (private / ".git").mkdir(parents=True)
            (private / "settings").mkdir()
            paths.append(private / "settings" / f"{domain}.json")
        self.host.set_live(domain, showComputerFonts=True)
        self.laptop.set_live(
            domain, showComputerFonts=False, showKeyboardLanguages=True, account="local"
        )
        self.host.sync()
        self.assertFalse(paths[0].exists())
        self.host.sync("sync-macos-defaults.py", "--monthly")
        paths[1].write_bytes(paths[0].read_bytes())
        self.laptop.sync("sync-macos-defaults.py", "--monthly")
        paths[0].write_bytes(paths[1].read_bytes())
        self.assertIn(key, self.host.sync("sync-macos-defaults.py", "--monthly"))
        self.assertEqual(
            self.host.get_live(domain), {"showComputerFonts": True, key: True}
        )
        self.assertFalse(self.laptop.get_live(domain)["showComputerFonts"])
        self.assertNotIn("account", paths[0].read_text())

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
