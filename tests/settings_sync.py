# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the settings syncs on one fake Mac, and its browser and power settings."""

from __future__ import annotations

import json
import os
import plistlib
import unittest
from pathlib import Path
from typing import cast, final, override

from tests.lib.settings_mac import (
    BROWSER_SETTING,
    DOMAIN,
    POWER_TABLE,
    Mac,
    SettingsTest,
)


@final
class CiRunnerTest(SettingsTest):
    """A CI runner, which machines.conf marks with ci after its role: it is no Mac of Tyler's."""

    @override
    def setUp(self) -> None:
        super().setUp()
        machines = self.host.repo / "scripts/setup/machines.conf"
        _ = machines.write_text(machines.read_text().rstrip("\n") + "   ci\n")
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="light", size="12", extra="runner")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items("Tailscale")

    def test_it_takes_the_repos_settings_and_carries_none_of_its_own(self) -> None:
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN),
            {"theme": "dark", "size": "18", "extra": "runner"},
        )
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.working_copy(), before)
        self.host.set_live(DOMAIN, extra="drifted", size="12")
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN),
            {"theme": "dark", "size": "18", "extra": "drifted"},
        )
        self.assertEqual(self.host.working_copy(), before)


@final
class NewMacTest(SettingsTest):
    """A Mac's first run, with no recorded base."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="light", size="12")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items()

    def test_it_takes_every_repo_value(self) -> None:
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.assertEqual(self.host.working_copy(), before)

    def test_new_domains_stay_local_but_known_apps_still_export_edits(self) -> None:
        self.host.set_live(DOMAIN, extra="local")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_login_items("Tailscale")
        self.host.sync()
        self.assertEqual(
            self.host.get_repo(DOMAIN),
            {"theme": "dark", "size": "18", "extra": "local"},
        )
        self.assertFalse(
            (
                self.host.repo / "scripts/setup/macos-defaults/com.example.other.json"
            ).exists()
        )
        self.assertEqual(self.host.get_live("com.example.other"), {"theme": "light"})
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.repo_login_items(), ["Rex", "Tailscale"])

    def test_adopt_puts_back_every_repo_value(self) -> None:
        self.host.sync()
        self.host.set_live(DOMAIN, size="14")
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--adopt")
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})
        self.assertEqual(self.host.working_copy(), before)

    def test_a_key_the_repo_starts_carrying_lands_over_its_own_value(self) -> None:
        conf = self.host.repo / "scripts/setup/macos-defaults.conf"
        conf.write_text(f"{DOMAIN} !font\n")
        self.host.set_live(DOMAIN, font="Menlo")
        self.host.sync()
        conf.write_text("# rules\n")
        self.host.set_repo(DOMAIN, theme="dark", size="18", font="Mono")
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN), {"theme": "dark", "size": "18", "font": "Mono"}
        )
        self.assertEqual(
            self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18", "font": "Mono"}
        )

    def test_a_login_item_lands_once_its_app_is_installed(self) -> None:
        later = str(self.host.apps / "Later.app")
        items = [
            {"name": "Rex", "path": self.host.app("Rex")},
            {"name": "Later", "path": later},
        ]
        (self.host.repo / "scripts/setup/login-items.json").write_text(
            json.dumps(items)
        )
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.assertEqual(self.host.repo_login_items(), ["Rex", "Later"])
        self.host.app("Later")
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Later", "Rex"])

    def test_an_app_it_lacks_is_left_alone(self) -> None:
        self.host.set_repo("com.example.laptop", theme="dark")
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live("com.example.laptop"), {})
        self.assertEqual(self.host.working_copy(), before)

    def test_an_app_with_only_bookkeeping_keys_takes_every_repo_value(self) -> None:
        self.host.set_repo("com.example.fresh", theme="dark")
        self.host.set_live("com.example.fresh", authToken="kept")
        self.host.sync()
        self.assertEqual(
            self.host.get_live("com.example.fresh"),
            {"authToken": "kept", "theme": "dark"},
        )

    def test_an_installed_app_takes_its_settings_before_its_first_launch(self) -> None:
        self.host.install("Fresh", "com.example.fresh")
        self.host.set_repo("com.example.fresh", theme="dark")
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live("com.example.fresh"), {"theme": "dark"})
        self.assertEqual(self.host.working_copy(), before)

    def test_apps_are_read_only_when_the_repo_has_settings_for_one_this_mac_may_lack(
        self,
    ) -> None:
        info = (
            Path(self.host.install("Blocks whoever reads it", "com.example.blocks"))
            / "Contents/Info.plist"
        )
        info.unlink()
        os.mkfifo(info)
        self.host.sync()

    def test_a_dry_run_previews_only_login_items_it_can_add(self) -> None:
        missing = str(self.host.apps / "Missing.app")
        items = [
            {"name": "Rex", "path": self.host.app("Rex")},
            {"name": "Missing", "path": missing},
        ]
        (self.host.repo / "scripts/setup/login-items.json").write_text(
            json.dumps(items)
        )
        output = self.host.sync("sync-macos-defaults.py", "--dry-run")
        self.assertIn("would add login item Rex", output)
        self.assertNotIn("Missing", output)

    def test_a_refused_login_item_change_is_named_and_retried(self) -> None:
        self.assertIn(
            "login item Rex: not added: refused",
            self.host.failing_sync(REFUSE_LOGIN_ITEMS="1"),
        )
        self.assertEqual(self.host.login_items(), [])
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.set_repo_login_items("Chrome")
        self.assertIn(
            "login item Chrome: not added: refused",
            self.host.failing_sync(REFUSE_LOGIN_ITEMS="1"),
        )
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome", "Rex"])

    def test_a_write_that_does_not_stick_is_named_and_retried(self) -> None:
        said = self.host.failing_sync(DROP_WRITES="size")
        self.assertIn(f'{DOMAIN} size: wrote "18", reads back "12"', said)
        self.assertNotIn("theme", said)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12"})
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})

    def test_a_refused_write_is_named_and_retried(self) -> None:
        said = self.host.failing_sync(REFUSE_WRITES="theme")
        self.assertIn(
            f"{DOMAIN} theme: defaults refused it: Could not write domain {DOMAIN}",
            said,
        )
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "light", "size": "18"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})

    def test_identical_defaults_refusals_have_identical_ledger_evidence(self) -> None:
        first = self.host.failing_sync(REFUSE_WRITES="theme")
        second = self.host.failing_sync(REFUSE_WRITES="theme")
        self.assertEqual(first, second)
        self.assertNotIn("defaults[", first)

    def test_watcher_defers_a_refused_write_until_the_daily_run(self) -> None:
        first = self.host.failing_sync("--watch-run", REFUSE_WRITES="theme")
        self.host.set_repo(DOMAIN, theme="dark", size="20")
        self.assertEqual(self.host.failing_sync("--watch-run"), first)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "light", "size": "20"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "20"})

    def test_watcher_attempts_and_reports_a_new_refusal(self) -> None:
        first = self.host.failing_sync("--watch-run", REFUSE_WRITES="theme")
        self.host.set_repo(DOMAIN, theme="gray", size="20")
        changed = self.host.failing_sync("--watch-run", REFUSE_WRITES="size")
        self.assertNotEqual(first, changed)
        self.assertIn(f"{DOMAIN} size: defaults refused it:", changed)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "gray", "size": "18"})

    def test_a_value_adopt_could_not_write_is_retried(self) -> None:
        self.host.failing_sync("--adopt", DROP_WRITES="size")
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})


@final
class SeedTest(SettingsTest):
    """A Mac whose own settings were kept apart from the repo, seeded once before its first two-way run."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="dark", size="12", own="kept")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items("Rex", "Tailscale")
        self.before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--seed")

    def test_the_seed_changes_neither_side(self) -> None:
        self.assertEqual(
            self.host.get_live(DOMAIN), {"theme": "dark", "size": "12", "own": "kept"}
        )
        self.assertEqual(self.host.working_copy(), self.before)

    def test_differences_from_before_the_seed_stay_as_they_are(self) -> None:
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN), {"theme": "dark", "size": "12", "own": "kept"}
        )
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.working_copy(), self.before)

    def test_a_change_made_here_after_the_seed_reaches_the_repo(self) -> None:
        self.host.set_live(DOMAIN, own="changed")
        self.host.sync()
        self.assertEqual(
            self.host.get_repo(DOMAIN),
            {"theme": "dark", "size": "18", "own": "changed"},
        )
        self.assertFalse(
            (
                self.host.repo / "scripts/setup/macos-defaults/com.example.other.json"
            ).exists()
        )

    def test_a_change_from_the_other_mac_after_the_seed_lands(self) -> None:
        self.host.set_repo(DOMAIN, theme="dark", size="20")
        self.host.sync()
        self.assertEqual(
            self.host.get_live(DOMAIN), {"theme": "dark", "size": "20", "own": "kept"}
        )


@final
class PowerTest(SettingsTest):
    def test_undo_power_requires_expected_value_and_is_itself_backed_up(self) -> None:
        self.host.set_power(POWER_TABLE["*"])
        self.host.sync("sync-power.py")
        records = list(self.host.home.rglob("*.plist"))
        (record,) = [
            path
            for path in records
            if cast("dict[str, object]", plistlib.loads(path.read_bytes())).get("kind")
            == "power"
        ]
        undo = ("sync-power.py", "--undo", str(record))
        self.assertNotEqual(
            self.host.run_sync(*undo, DROP_WRITES="disablesleep").returncode, 0
        )
        self.host.sync(*undo)
        self.assertEqual(self.host.power()["-a disablesleep"], "0")
        self.assertGreater(len(list(self.host.home.rglob("*.plist"))), len(records))
        self.assertNotEqual(self.host.run_sync(*undo).returncode, 0)

    def test_unreadable_power_key_never_triggers_a_write(self) -> None:
        self.host.set_power({"-c sleep": "1"})
        self.assertNotEqual(self.host.run_sync("sync-power.py").returncode, 0)
        self.assertEqual(self.host.power(), {"-c sleep": "1"})

    def test_each_mac_takes_its_roles_power_settings_and_keeps_its_own_changes(
        self,
    ) -> None:
        shared = POWER_TABLE["*"]
        no_settings: dict[str, str] = {}
        for mac, role_settings in (
            (self.host, POWER_TABLE["agent"]),
            (self.laptop, no_settings),
        ):
            with self.subTest(mac.home.parent.name):
                mac.set_power(
                    {"-c sleep": "1", "-c displaysleep": "2", "-b displaysleep": "3"}
                )
                mac.sync("sync-power.py")
                self.assertEqual(mac.power(), {**shared, **role_settings})
                mac.set_power({**mac.power(), "-c displaysleep": "20"})
                mac.sync("sync-power.py")
                self.assertEqual(
                    mac.power(), {**shared, **role_settings, "-c displaysleep": "20"}
                )

    def test_a_mac_without_a_battery_skips_its_settings(self) -> None:
        self.host.set_power({"-c sleep": "1", "-c displaysleep": "2"})
        self.host.sync("sync-power.py")
        role_settings = {**POWER_TABLE["*"], **POWER_TABLE["agent"]}
        self.assertEqual(
            self.host.power(),
            {
                key: value
                for key, value in role_settings.items()
                if not key.startswith("-b")
            },
        )

    def test_the_daily_sync_leaves_power_alone(self) -> None:
        self.host.set_power({"-c sleep": "1"})
        self.host.sync()
        self.assertEqual(self.host.power(), {"-c sleep": "1"})

    def test_power_settings_tyler_leaves_for_later_wait_for_the_next_run(self) -> None:
        needs_you = self.host.repo / "scripts/bin/needs-you.sh"
        needs_you.write_text(
            "#!/bin/bash\n[[ $1 == --where ]] && { echo tab; exit 0; }\nexit 75\n"
        )
        needs_you.chmod(0o755)
        before = {"-c sleep": "1", "-c displaysleep": "2", "-b displaysleep": "3"}
        self.host.set_power(before)
        result = self.host.run_sync("sync-power.py", SUDO_ASKS="1")
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertIn(
            "you closed the tab that asked for sudo; the next run asks again",
            result.stderr,
        )
        self.assertEqual(self.host.power(), before)
        self.host.sync("sync-power.py")
        self.assertEqual(
            self.host.power(), {**POWER_TABLE["*"], **POWER_TABLE["agent"]}
        )

    def test_a_power_setting_that_does_not_stick_is_named_and_retried(self) -> None:
        self.host.set_power(POWER_TABLE["*"])
        result = self.host.run_sync("sync-power.py", DROP_WRITES="disablesleep")
        self.assertEqual(result.returncode, 1)
        self.assertIn("power setting -a disablesleep: readback failed", result.stderr)
        self.host.sync("sync-power.py")
        self.assertEqual(self.host.power()["-a disablesleep"], "1")


@final
class BrowserTest(SettingsTest):
    def write_chrome(self, mac: Mac, *, saver: bool) -> Path:
        path = mac.home / "Library/Application Support/Google/Chrome/Local State"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"example_mode": {"enabled": saver}}))
        return path

    def read_chrome(self, path: Path) -> object:
        state = cast("dict[str, dict[str, object]]", json.loads(path.read_text()))
        return state["example_mode"]["enabled"]

    def test_a_browser_setting_changed_on_either_mac_reaches_the_other(self) -> None:
        self.write_chrome(self.laptop, saver=False)
        self.laptop.sync("sync-browser-local-state.py")
        exported = self.laptop.repo / "scripts/setup/browser-local-state/chrome.json"
        self.assertEqual(
            cast("dict[str, object]", json.loads(exported.read_text())),
            {BROWSER_SETTING: False},
        )

        self.host.pull_from(self.laptop)
        path = self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(self.read_chrome(path), False)

        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.laptop.pull_from(self.host)
        self.laptop.sync("sync-browser-local-state.py")
        self.assertEqual(
            self.read_chrome(
                self.laptop.home
                / "Library/Application Support/Google/Chrome/Local State"
            ),
            True,
        )
        self.assertEqual(self.host.ledger(), [])

    def test_a_mac_starts_the_browser_file(self) -> None:
        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        exported = self.host.repo / "scripts/setup/browser-local-state/chrome.json"
        self.assertEqual(
            cast("dict[str, object]", json.loads(exported.read_text())),
            {BROWSER_SETTING: True},
        )

    def test_a_seeded_mac_keeps_a_setting_it_lacks_until_it_sets_one(self) -> None:
        repo_file = self.host.repo / "scripts/setup/browser-local-state/chrome.json"
        repo_file.write_text(json.dumps({BROWSER_SETTING: False}))
        path = self.host.home / "Library/Application Support/Google/Chrome/Local State"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        self.host.sync("sync-browser-local-state.py", "--seed")
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(cast("object", json.loads(path.read_text())), {})
        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(
            cast("dict[str, object]", json.loads(repo_file.read_text())),
            {BROWSER_SETTING: True},
        )


if __name__ == "__main__":
    unittest.main()
