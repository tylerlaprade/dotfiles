# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the settings syncs on two fake Macs that carry settings to each other."""

from __future__ import annotations

import json
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from typing import cast, final, override

from tests.lib.settings_mac import DOMAIN, SettingsTest

REPOSITORY = Path(__file__).resolve().parents[1]


@final
class ShortcutsTest(SettingsTest):
    def test_old_base_cannot_erase_whitelisted_settings(self) -> None:
        domain = "com.meta.endo"
        rules = Path("scripts/setup/macos-defaults.conf")
        _ = (self.laptop.repo / rules).write_text((REPOSITORY / rules).read_text())
        values = {
            "endo_dictation_key": "holdRightOption",
            "endo_vanilla_quick_invoke_binding": "optionSpace",
            "endo_layout_ambient": "hidden",
            "endo_show_menu_bar_item": "yes",
        }
        self.laptop.set_live(domain, **values)
        self.laptop.set_repo(domain, **values)
        self.laptop.sync("sync-macos-defaults.py", "--seed")
        self.laptop.set_repo(domain)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live(domain), values)
        self.assertEqual(self.laptop.get_repo(domain), {})

    def test_account_shortcuts_report_only_names(self) -> None:
        home = self.host.home
        domain = "com.zeitalabs.jottleai"
        app = home / "Applications/Monologue.app/Contents"
        app.mkdir(parents=True)
        _ = (app / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": domain})
        )
        prefs = home / "Library/Preferences"
        prefs.mkdir(parents=True)
        _ = (prefs / f"{domain}.plist").write_bytes(
            plistlib.dumps(
                {"myHotKey": "private", "shortcut": "private", "other": "private"}
            )
        )
        result = subprocess.run(
            [
                sys.executable,
                str(REPOSITORY / "scripts/sync/check-app-settings.py"),
                "--dry-run",
            ],
            env={"HOME": str(home)},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn(f"Monologue ({domain}): myHotKey, shortcut", result.stdout)
        self.assertNotIn("private", result.stdout)

    def test_seeded_mac_waits_for_other_mac(self) -> None:
        domain = "com.meta.endo"
        bindings = Path(".codex/keybindings.json")
        rules = REPOSITORY / "scripts/setup/macos-defaults.conf"
        script = "sync-app-settings.py"

        def sync_apps(home: Path) -> None:
            _ = subprocess.run(
                [sys.executable, str(home / "Code/dotfiles/scripts/sync" / script)],
                env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                capture_output=True,
                text=True,
                check=True,
            )

        for mac, option, command in (
            (self.host, "holdOption", "LeftCommand"),
            (self.laptop, "doubleTapRightOption", "RightCommand"),
        ):
            (mac.home / "Code").mkdir()
            (mac.home / "Code/dotfiles").symlink_to(mac.repo)
            (mac.home / bindings).parent.mkdir()
            _ = (mac.home / bindings).write_text(
                json.dumps([{"command": "globalDictationHold", "key": command}])
            )
            _ = (mac.repo / "scripts/setup/macos-defaults.conf").write_text(
                rules.read_text()
            )
            mac.set_repo(domain)
            mac.set_live(
                domain,
                endo_dictation_key=option,
                endo_vanilla_quick_invoke_binding="optionSpace",
                endo_analytics_session_id="private",
                **dict.fromkeys(("future_token", "unexpected"), "private"),
            )
        base = self.host.home / ".local/state/dotfiles-sync/chatgpt-keybindings.json"
        _ = self.host.sync("sync-macos-defaults.py", "--seed")
        _ = base.write_text(
            json.dumps(
                {
                    "text": "",
                    "live": {"[]": (self.host.home / bindings).read_text()},
                    "repo": {},
                }
            )
        )
        for _ in range(2):
            self.host.sync()
            sync_apps(self.host.home)
            self.assertFalse((self.host.repo / bindings).exists())
            self.assertEqual(self.host.get_repo(domain), {})
        self.laptop.set_live(
            domain,
            endo_vanilla_dictation_toggle_key="holdRightOption",
            endo_vanilla_dictation_auto_send_enabled=True,
            endo_vanilla_dictation_streaming_enabled=False,
        )
        self.laptop.sync()
        sync_apps(self.laptop.home)
        self.assertEqual(
            self.laptop.get_repo(domain),
            {
                "endo_dictation_key": "doubleTapRightOption",
                "endo_vanilla_dictation_toggle_key": "holdRightOption",
                "endo_vanilla_dictation_auto_send_enabled": True,
                "endo_vanilla_dictation_streaming_enabled": False,
                "endo_vanilla_quick_invoke_binding": "optionSpace",
            },
        )
        self.host.pull_from(self.laptop)
        (self.host.repo / bindings).parent.mkdir()
        shared = self.laptop.repo / bindings
        local = self.host.repo / bindings
        _ = local.write_text(shared.read_text())
        self.host.sync()
        sync_apps(self.host.home)
        self.assertEqual(
            self.host.get_live(domain)["endo_dictation_key"], "doubleTapRightOption"
        )
        self.assertEqual(
            self.host.get_live(domain)["endo_vanilla_dictation_toggle_key"],
            "holdRightOption",
        )
        self.assertEqual(self.host.get_live(domain)["unexpected"], "private")
        self.assertEqual(
            (self.host.home / bindings).read_text(),
            (self.laptop.home / bindings).read_text(),
        )
        self.assertEqual(local.read_text(), shared.read_text())
        original = shared.read_text()
        _ = (self.host.home / bindings).write_text("[]")
        sync_apps(self.host.home)
        _ = shared.write_text(local.read_text())
        sync_apps(self.laptop.home)
        self.assertEqual((self.laptop.home / bindings).read_text(), original)
        self.assertEqual((self.host.home / bindings).read_text(), "[]")


@final
class TwoMacsTest(SettingsTest):
    """Both Macs synced once, each carrying its changes to the other through the repo."""

    @override
    def setUp(self) -> None:
        super().setUp()
        for mac in (self.laptop, self.host):
            mac.set_repo(DOMAIN, theme="dark", size="18")
            mac.set_live(DOMAIN, theme="dark", size="18")
            mac.set_repo_login_items("Rex")
            mac.set_login_items("Rex")
            mac.sync()

    def test_a_change_on_either_mac_reaches_the_other(self) -> None:
        self.host.set_live(DOMAIN, size="14", extra="new")
        self.host.sync()
        self.assertEqual(
            self.host.get_repo(DOMAIN), {"theme": "dark", "size": "14", "extra": "new"}
        )
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_live(DOMAIN),
            {"theme": "dark", "size": "14", "extra": "new"},
        )
        self.laptop.set_live(DOMAIN, theme="solarized")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN),
            {"theme": "solarized", "size": "14", "extra": "new"},
        )
        self.assertEqual(self.host.ledger(), [])

    def test_when_both_change_a_setting_the_newer_change_wins_on_both(self) -> None:
        self.laptop.set_live(DOMAIN, size="14")
        self.laptop.sync()
        self.host.set_live(DOMAIN, size="16")
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        for mac in (self.laptop, self.host):
            self.assertEqual(mac.get_live(DOMAIN), {"theme": "dark", "size": "16"})
            self.assertEqual(mac.get_repo(DOMAIN), {"theme": "dark", "size": "16"})

    def test_a_setting_removed_on_one_mac_is_removed_on_the_other(self) -> None:
        values = self.laptop.get_live(DOMAIN)
        del values["size"]
        (self.laptop.live / f"{DOMAIN}.plist").write_bytes(plistlib.dumps(values))
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo(DOMAIN), {"theme": "dark"})
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark"})

    def test_missing_store_and_unreadable_domain_do_not_remove_settings(self) -> None:
        (self.host.repo / f"scripts/setup/macos-defaults/{DOMAIN}.json").unlink()
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})
        self.laptop.sync(UNREADABLE_DOMAIN=DOMAIN)
        self.assertEqual(self.laptop.get_repo(DOMAIN), {"theme": "dark", "size": "18"})

    def test_imagent_exclusion_applies_to_old_bases_and_adopt(self) -> None:
        domain = "com.apple.imagent"
        key = "com.apple.messages-cache-delete.purge_markers"
        rules = Path("scripts/setup/macos-defaults.conf")
        path = self.host.repo / rules
        _ = path.write_text(f"+{domain}\n")
        self.host.set_live(domain, **{key: "local", "other": "keep"})
        self.host.set_repo(domain, **{key: "local", "other": "keep"})
        self.host.sync("sync-macos-defaults.py", "--seed")
        _ = path.write_text((REPOSITORY / rules).read_text())
        self.host.set_repo(domain, other="keep")
        self.host.sync()
        self.assertEqual(self.host.get_live(domain)[key], "local")
        self.assertNotIn(key, self.host.get_repo(domain))
        self.host.set_repo(domain, **{key: "ignored", "other": "keep"})
        self.host.sync("sync-macos-defaults.py", "--adopt")
        self.assertEqual(self.host.get_live(domain)[key], "local")

    def test_an_app_gone_from_one_mac_removes_none_of_its_settings(self) -> None:
        for mac in (self.laptop, self.host):
            mac.set_repo("com.example.editor", font="Mono")
            mac.set_live("com.example.editor", font="Mono")
            mac.sync()
        (self.host.live / "com.example.editor.plist").unlink()
        self.host.sync()
        self.assertEqual(self.host.get_repo("com.example.editor"), {"font": "Mono"})
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live("com.example.editor"), {"font": "Mono"})

    def test_a_key_only_the_other_macs_system_keeps_is_not_removed(self) -> None:
        self.laptop.set_live(DOMAIN, newer_only="on")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.assertIn(
            f"{DOMAIN} newer_only: wrote",
            self.host.failing_sync(DROP_WRITES="newer_only"),
        )
        self.assertEqual(
            self.host.get_repo(DOMAIN),
            {"theme": "dark", "size": "18", "newer_only": "on"},
        )
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_live(DOMAIN),
            {"theme": "dark", "size": "18", "newer_only": "on"},
        )

    def test_a_removal_that_does_not_land_is_named_and_retried(self) -> None:
        self.host.set_repo(DOMAIN, theme="dark")
        self.assertIn(
            f"{DOMAIN} size: defaults refused to remove it: Could not delete size",
            self.host.failing_sync(REFUSE_WRITES="size"),
        )
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark"})

    def test_a_value_it_cannot_carry_is_not_a_removal(self) -> None:
        self.host.set_live(DOMAIN, size="2026-12-04T10:00:00")
        self.host.sync()
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18"})

    def test_login_items_carry_both_ways(self) -> None:
        self.host.set_login_items("Rex", "Chrome")
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Chrome", "Rex"])
        self.laptop.set_login_items("Chrome")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome"])

    def test_a_binary_value_changed_on_either_mac_reaches_the_other(self) -> None:
        self.laptop.set_live(DOMAIN, blob={"data": b"laptop"})
        self.laptop.sync()
        exported = self.laptop.repo / f"scripts/setup/macos-plists/{DOMAIN}.blob.plist"
        self.assertEqual(
            cast("dict[str, object]", plistlib.loads(exported.read_bytes())),
            {"blob": {"data": b"laptop"}},
        )
        entries = cast(
            "dict[str, object]",
            json.loads(
                (
                    self.laptop.repo / f"scripts/setup/macos-defaults/{DOMAIN}.json"
                ).read_text()
            ),
        )
        self.assertEqual(
            entries["blob"],
            {"type": "plist-file", "file": f"macos-plists/{DOMAIN}.blob.plist"},
        )
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN)["blob"], {"data": b"laptop"})
        self.host.set_live(DOMAIN, blob={"data": b"host"})
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live(DOMAIN)["blob"], {"data": b"host"})

    def test_discord_login_belongs_to_the_personal_mac(self) -> None:
        self.laptop.set_login_items("Discord", "Rex")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.set_login_items("Discord", "Chrome", "Rex")
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome", "Rex"])
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Chrome", "Discord", "Rex"])
        self.laptop.set_login_items("Chrome", "Rex")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.set_login_items("Discord", "Chrome", "Rex")
        self.host.sync()
        self.assertEqual(self.host.repo_login_items(), ["Chrome", "Rex"])
        self.assertEqual(self.host.login_items(), ["Chrome", "Rex"])

    def test_hex_starts_only_through_its_launch_agent(self) -> None:
        self.host.set_login_items("Rex", "Hex")
        self.host.sync()
        self.assertEqual(self.host.repo_login_items(), ["Rex"])
        self.laptop.set_repo_login_items("Rex", "Hex")
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Rex"])
        job = cast(
            "dict[str, object]",
            plistlib.loads(
                (REPOSITORY / "LaunchAgents/com.tylerlaprade.hex.plist").read_bytes()
            ),
        )
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(
            job["ProgramArguments"],
            [
                "/usr/bin/open",
                "-g",
                "-a",
                "/Applications/Hex.app",
                "--env",
                "HEX_RETAIN_DICTATION_AUDIO=5",
                "--args",
                "app",
                "--hidden",
            ],
        )

    def test_a_login_item_whose_app_is_gone_is_left_out(self) -> None:
        (self.laptop.live / "login-items").write_text(
            f"{self.laptop.app('Rex')}\n{self.laptop.apps / 'Gone.app'}"
        )
        said = self.laptop.sync()
        self.assertIn("login item Gone: its app", said)
        self.assertEqual(self.laptop.repo_login_items(), ["Rex"])

    def test_an_app_with_only_bookkeeping_keys_starts_no_repo_file(self) -> None:
        self.laptop.set_live("com.example.fresh", authToken="kept")
        self.laptop.sync()
        self.assertFalse(
            (
                self.laptop.repo / "scripts/setup/macos-defaults/com.example.fresh.json"
            ).exists()
        )

    def test_a_timestamp_on_apples_own_clock_starts_no_repo_file(self) -> None:
        self.laptop.set_live(
            "com.example.store", SKPurchaseIntentUpdatesLastChecked=818302975.985501
        )
        self.laptop.sync()
        self.assertFalse(
            (
                self.laptop.repo / "scripts/setup/macos-defaults/com.example.store.json"
            ).exists()
        )

    def test_a_dry_run_lists_what_would_reach_the_repo_and_writes_nothing(self) -> None:
        self.host.set_live(DOMAIN, size="14")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_login_items("Rex", "Chrome")
        before = self.host.working_copy()
        said = self.host.sync("sync-macos-defaults.py", "--dry-run")
        self.assertIn(f'would carry {DOMAIN} size = "14" to the repo', said)
        self.assertIn('would carry com.example.other theme = "light" to the repo', said)
        self.assertIn("would carry login item", said)
        self.assertEqual(self.host.working_copy(), before)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "14"})


if __name__ == "__main__":
    unittest.main()
