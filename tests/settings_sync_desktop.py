# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the settings syncs of a fake Mac's desktop: its default apps, Dock and Night Shift."""

from __future__ import annotations

import plistlib
import unittest
from typing import TYPE_CHECKING, cast, final

from tests.lib.settings_mac import DOMAIN, SettingsTest

if TYPE_CHECKING:
    from pathlib import Path


@final
class DesktopTest(SettingsTest):
    def pending_browser(self) -> None:
        self.host.install("Brave Browser", "com.brave.Browser")
        self.host.set_default_apps(http="com.apple.safari")
        self.host.set_repo_file(
            "default-apps.json", {"scheme http": "com.brave.browser"}
        )

    def backup(self, kind: str, key: str) -> Path:
        for path in sorted(
            (self.host.home / ".local/state/dotfiles-sync/undo").glob("*.plist"),
            reverse=True,
        ):
            record = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
            if record["kind"] == kind and record["key"] == key:
                return path
        raise AssertionError("missing undo record")

    def restore(self, kind: str, key: str) -> None:
        record = self.backup(kind, key)
        self.host.sync("sync-macos-defaults.py", "--undo", str(record))
        self.assertNotEqual(record, self.backup(kind, key))

    def test_defaults_undo_checks_the_current_value_and_saves_the_inverse(self) -> None:
        self.host.set_live(DOMAIN, theme="light")
        self.host.set_repo(DOMAIN, theme="dark", extra="new")
        self.host.sync()
        self.restore("macos-defaults", "extra")
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark"})
        self.restore("macos-defaults", "extra")
        self.assertEqual(self.host.get_live(DOMAIN)["extra"], "new")
        self.host.set_live(DOMAIN, theme="other")
        self.assertIn(
            "Undo refused",
            self.host.failing_sync(
                "--undo", str(self.backup("macos-defaults", "theme"))
            ),
        )
        self.assertEqual(self.host.get_live(DOMAIN)["theme"], "other")

    def test_unreadable_domain_and_failed_backup_block_adopt(self) -> None:
        self.host.set_live(DOMAIN, theme="light")
        self.host.set_repo(DOMAIN, theme="dark")
        self.host.failing_sync("--adopt", UNREADABLE_DOMAIN=DOMAIN)
        self.assertEqual(self.host.get_live(DOMAIN)["theme"], "light")
        folder = self.host.home / ".local/state/dotfiles-sync/undo"
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o755)
        self.host.failing_sync("--adopt")
        self.assertEqual(self.host.get_live(DOMAIN)["theme"], "light")

    def test_dock_restarts_after_list_replacement_and_raw_tile_undo(
        self,
    ) -> None:
        notes = self.host.app("Notes")
        safari = self.host.app("Safari")
        self.host.set_dock(safari)
        domain = "com.apple.dock"
        key = "persistent-apps"
        tiles = cast("list[dict[str, object]]", self.host.get_live(domain)[key])
        tiles[0]["opaque"] = b"data"
        tiles.insert(0, {"tile-type": "spacer-tile"})
        self.host.set_live(domain, **{key: tiles})
        self.host.set_repo_file("dock.json", {key: [notes]})
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])
        restarted = self.host.live / "restarted"
        self.assertTrue(restarted.exists())
        restarted.unlink()
        self.restore("macos-defaults", key)
        self.assertEqual(self.host.get_live(domain)[key], tiles)
        self.assertTrue(restarted.exists())

    def test_only_services_with_verified_changes_restart(self) -> None:
        rules = self.host.repo / "scripts/setup/macos-defaults.conf"
        _ = rules.write_text(
            "+com.apple.finder\n+com.apple.systemuiserver\n+com.apple.dock\n"
        )
        _ = (self.host.fakes / "killall").write_text(
            '#!/bin/bash\necho "$1" >> "$LIVE/restarted"\n'
        )
        for domain in (
            "com.apple.finder",
            "com.apple.systemuiserver",
            "com.apple.dock",
        ):
            self.host.set_live(domain, theme="old")
            self.host.set_repo(domain, theme="new")
        self.host.set_live("com.docker.docker", mode="old")
        self.host.set_repo("com.docker.docker", mode="new")
        restarted = self.host.live / "restarted"
        self.host.failing_sync(DROP_WRITES="theme")
        self.assertEqual(self.host.get_live("com.docker.docker")["mode"], "new")
        self.assertFalse(restarted.exists())
        self.host.sync()
        self.host.sync()
        self.host.sync("sync-macos-defaults.py", "--adopt")
        self.assertCountEqual(
            restarted.read_text().splitlines(), ["Dock", "Finder", "SystemUIServer"]
        )

    def test_login_and_default_app_undo(self) -> None:
        self.pending_browser()
        self.host.set_repo_login_items("Rex")
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.restore("default-apps", "scheme http")
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})
        self.restore("login-items", self.host.app("Rex"))
        self.assertEqual(self.host.login_items(), [])
        self.restore("login-items", self.host.app("Rex"))
        self.assertEqual(self.host.login_items(), ["Rex"])

    def test_unassigned_handler_requires_manual_restore(self) -> None:
        self.host.install("Editor", "com.example.Editor")
        self.host.set_repo_file(
            "default-apps.json", {"scheme editor": "com.example.editor"}
        )
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        record = self.backup("default-apps", "scheme editor")
        self.assertIn("manually", self.host.failing_sync("--undo", str(record)))
        self.assertEqual(self.host.asked(), ["scheme editor"])

    def test_incomplete_night_shift_read_is_never_written(self) -> None:
        self.host.set_night_shift(mode=2)
        self.host.set_repo_file("night-shift.json", {"mode": 1})
        self.host.sync()
        self.assertEqual(self.host.night_shift(), {"mode": 2})

    def test_removal_undo_restores_an_agreed_key(self) -> None:
        self.host.set_live(DOMAIN, first="keep", second="keep", third="restore")
        self.host.set_repo(DOMAIN, first="keep", second="keep", third="restore")
        self.host.sync()
        self.host.set_repo(DOMAIN, first="keep", second="keep")
        self.host.sync()
        self.assertNotIn("third", self.host.get_live(DOMAIN))
        self.restore("macos-defaults", "third")
        self.assertEqual(self.host.get_live(DOMAIN)["third"], "restore")

    def test_partial_night_shift_write_can_be_undone(self) -> None:
        local = {"from": "20:00", "to": "06:30", "mode": 2, "strength": 0.5}
        self.host.set_night_shift(**local)
        self.host.set_repo_file("night-shift.json", {"mode": 1, "strength": 0.2})
        self.host.sync(NO_LOCATION="1")
        self.assertEqual(self.host.night_shift(), {**local, "strength": 0.2})
        self.restore("night-shift", "strength")
        self.assertEqual(self.host.night_shift(), local)

    def test_a_mac_lists_the_default_apps_that_wait_and_asks_nothing(self) -> None:
        self.pending_browser()
        before = self.host.working_copy()
        said = self.host.sync()
        self.assertIn(
            "needs you: Default app changes wait for you to confirm them: http links open with com.brave.browser instead of com.apple.safari",
            said,
        )
        self.assertIn("--confirm-default-apps", said)
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.working_copy(), before)

    def test_what_waits_reaches_the_ledger_once(self) -> None:
        self.pending_browser()
        self.host.sync()
        self.host.sync()
        self.assertEqual(len(self.host.ledger()), 1)
        self.host.install("Mailer", "com.example.Mailer")
        self.host.set_repo_file(
            "default-apps.json",
            {"scheme http": "com.brave.browser", "scheme mailto": "com.example.mailer"},
        )
        self.host.sync()
        reports = self.host.ledger()
        self.assertEqual(len(reports), 2)
        self.assertIn("mailto links open with com.example.mailer", reports[1])
        self.assertNotIn("http links", reports[1])

    def test_confirming_makes_each_change_that_waits_for_an_installed_app(self) -> None:
        self.pending_browser()
        self.host.set_default_apps(http="com.apple.safari", mailto="com.apple.mail")
        self.host.set_repo_file(
            "default-apps.json",
            {"scheme http": "com.brave.browser", "scheme mailto": "com.example.mailer"},
        )
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(
            self.host.default_apps(),
            {"http": "com.brave.browser", "mailto": "com.apple.mail"},
        )
        self.host.install("Mailer", "com.example.Mailer")
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(
            self.host.default_apps(),
            {"http": "com.brave.browser", "mailto": "com.example.mailer"},
        )
        self.assertEqual(self.host.asked(), ["scheme http", "scheme mailto"])
        self.assertNotIn("needs you", self.host.sync())
        self.assertEqual(self.host.working_copy(), before)

    def test_a_dismissed_change_waits_and_is_offered_again(self) -> None:
        self.pending_browser()
        self.host.sync()
        said = self.host.sync(
            "sync-macos-defaults.py", "--confirm-default-apps", NOT_CONFIRMED="http"
        )
        self.assertIn(
            "default app for scheme http: not confirmed, so it waits to be offered again: The user declined",
            said,
        )
        self.assertIn(
            "needs you: Default app changes wait for you to confirm them: http links",
            said,
        )
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})
        self.host.sync()
        self.assertEqual(len(self.host.ledger()), 2)
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.asked(), ["scheme http", "scheme http"])
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser"})

    def test_a_browser_is_asked_about_before_the_types_it_brings(self) -> None:
        self.pending_browser()
        self.host.set_default_apps(
            http="com.apple.safari", **{"public.html": "com.apple.safari"}
        )
        self.host.set_repo_file(
            "default-apps.json",
            {
                "scheme http": "com.brave.browser",
                "type public.html all": "com.brave.browser",
            },
        )
        self.host.sync(
            "sync-macos-defaults.py",
            "--confirm-default-apps",
            CHANGES_WITH="http:public.html",
        )
        self.assertEqual(self.host.asked(), ["scheme http"])
        self.assertEqual(
            self.host.default_apps(),
            {"http": "com.brave.browser", "public.html": "com.brave.browser"},
        )

    def test_a_change_macos_refuses_is_named_and_still_waits(self) -> None:
        self.host.install("Editor", "com.example.Editor")
        self.host.set_repo_file(
            "default-apps.json", {"scheme editor": "com.example.editor"}
        )
        said = self.host.failing_sync("--confirm-default-apps", REFUSED="editor")
        self.assertIn(
            "default app for scheme editor: com.example.editor: default-apps: no app on this Mac is com.example.editor",
            said,
        )
        self.assertIn(
            "editor links open with com.example.editor instead of no app",
            self.host.sync(),
        )

    def test_confirming_waits_for_a_session_in_the_desktop(self) -> None:
        self.pending_browser()
        said = self.host.failing_sync(
            "--confirm-default-apps", SESSION_KIND="Background"
        )
        self.assertIn(
            "default apps: 1 wait for a terminal in this Mac's desktop session", said
        )
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})

    def test_the_types_macos_derives_are_left_alone(self) -> None:
        self.host.install("Brave Browser", "com.brave.Browser")
        self.host.set_default_apps(http="com.brave.browser")
        self.host.set_repo_file(
            "default-apps.json",
            {
                "scheme http": "com.brave.browser",
                "type com.apple.default-app.web-browser all": "com.brave.browser",
            },
        )
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser"})
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.working_copy(), before)

    def test_a_mac_carries_only_the_default_apps_listed(self) -> None:
        self.laptop.install("Safari", "com.apple.Safari")
        self.laptop.install("Brave Browser", "com.brave.Browser")
        self.laptop.set_default_apps(http="com.apple.safari")
        self.laptop.set_repo_file(
            "default-apps.json", {"scheme http": "com.apple.safari"}
        )
        self.laptop.sync()
        self.laptop.set_default_apps(
            http="com.brave.browser",
            steam="com.valvesoftware.steam",
            **{"public.url": "com.google.chrome"},
        )
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_repo_file("default-apps.json"),
            {"scheme http": "com.brave.browser"},
        )

    def test_macos_falling_back_from_an_app_this_mac_lacks_reaches_no_repo(
        self,
    ) -> None:
        self.laptop.install("Mail", "com.apple.mail")
        self.laptop.set_default_apps(mailto="com.example.mailer")
        self.laptop.set_repo_file(
            "default-apps.json", {"scheme mailto": "com.example.mailer"}
        )
        self.laptop.sync()
        self.laptop.set_default_apps(mailto="com.apple.mail")
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_repo_file("default-apps.json"),
            {"scheme mailto": "com.example.mailer"},
        )

    def test_a_change_the_person_dismissed_stays_in_the_repo_and_waits(self) -> None:
        self.laptop.install("Safari", "com.apple.Safari")
        self.laptop.install("Brave Browser", "com.brave.Browser")
        self.laptop.set_default_apps(http="com.apple.safari")
        self.laptop.set_repo_file(
            "default-apps.json", {"scheme http": "com.apple.safari"}
        )
        self.laptop.sync()
        self.laptop.set_repo_file(
            "default-apps.json", {"scheme http": "com.brave.browser"}
        )
        self.laptop.sync(
            "sync-macos-defaults.py", "--confirm-default-apps", NOT_CONFIRMED="http"
        )
        self.assertEqual(
            self.laptop.get_repo_file("default-apps.json"),
            {"scheme http": "com.brave.browser"},
        )
        self.assertIn(
            "http links open with com.brave.browser instead of com.apple.safari",
            self.laptop.sync(),
        )

    def test_a_mac_takes_the_dock_apps_it_has_and_keeps_the_others_in_the_repo(
        self,
    ) -> None:
        notes = self.host.app("Notes")
        later = str(self.host.apps / "Later.app")
        self.host.set_dock(self.host.app("Safari"))
        self.host.set_repo_file(
            "dock.json", {"persistent-apps": [notes, later], "persistent-others": []}
        )
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])
        safari = self.host.app("Safari")
        self.host.set_dock(safari, notes)
        self.host.sync()
        self.assertEqual(
            self.host.get_repo_file("dock.json"),
            {"persistent-apps": [safari, notes, later], "persistent-others": []},
        )
        self.host.app("Later")
        self.host.sync()
        self.assertEqual(self.host.dock(), [safari, notes, later])
        self.assertNotEqual(self.host.working_copy(), before)

    def test_a_dock_that_does_not_stick_is_named_and_retried(self) -> None:
        notes = self.host.app("Notes")
        safari = self.host.app("Safari")
        self.host.set_dock(safari)
        self.host.set_live("com.apple.dock", **{"persistent-others": []})
        self.host.set_repo_file(
            "dock.json", {"persistent-apps": [notes], "persistent-others": []}
        )
        self.assertIn(
            "the Dock's persistent-apps: wrote",
            self.host.failing_sync(DROP_WRITES="persistent-apps"),
        )
        self.assertEqual(self.host.dock(), [safari])
        self.assertFalse((self.host.live / "restarted").exists())
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])

    def test_its_dock_reaches_the_repo(self) -> None:
        notes = self.laptop.app("Notes")
        self.laptop.set_dock(notes)
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_repo_file("dock.json"),
            {"persistent-apps": [notes]},
        )

    def test_sunset_to_sunrise_without_location_services_is_a_step_for_the_person(
        self,
    ) -> None:
        sunset = {"from": "20:00", "mode": 1, "strength": 0.2, "to": "06:30"}
        self.host.set_repo_file("night-shift.json", sunset)
        self.host.set_night_shift(**{**sunset, "mode": 2, "strength": 0.5})
        said = self.host.sync(NO_LOCATION="1")
        self.assertIn(
            "needs you: Night Shift's Sunset to Sunrise needs Location Services", said
        )
        self.assertEqual(self.host.night_shift(), {**sunset, "mode": 2})
        self.host.sync()
        self.assertEqual(self.host.night_shift(), sunset)

    def test_night_shift_carries_both_ways(self) -> None:
        schedule = {"from": "20:00", "mode": 2, "strength": 0.2, "to": "06:30"}
        self.laptop.set_night_shift(**schedule)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo_file("night-shift.json"), schedule)
        self.host.set_repo_file("night-shift.json", schedule)
        self.host.set_night_shift(**{**schedule, "mode": 0})
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.night_shift(), schedule)
        self.assertEqual(self.host.working_copy(), before)
        self.host.set_night_shift(**{**schedule, "strength": 0.5})
        self.host.sync()
        self.assertEqual(
            self.host.get_repo_file("night-shift.json"), {**schedule, "strength": 0.5}
        )


if __name__ == "__main__":
    unittest.main()
