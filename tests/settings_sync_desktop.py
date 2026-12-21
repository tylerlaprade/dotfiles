# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the settings syncs of a fake Mac's desktop: its default apps, Dock and Night Shift."""

from __future__ import annotations

import unittest
from typing import final

from tests.lib.settings_mac import SettingsTest


@final
class DesktopTest(SettingsTest):
    def pending_browser(self) -> None:
        self.host.install("Brave Browser", "com.brave.Browser")
        self.host.set_default_apps(http="com.apple.safari")
        self.host.set_repo_file(
            "default-apps.json", {"scheme http": "com.brave.browser"}
        )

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
        self.host.set_repo_file(
            "dock.json", {"persistent-apps": [notes], "persistent-others": []}
        )
        self.assertIn(
            "the Dock's persistent-apps: wrote",
            self.host.failing_sync(DROP_WRITES="persistent-apps"),
        )
        self.assertEqual(self.host.dock(), [safari])
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])

    def test_its_dock_reaches_the_repo(self) -> None:
        notes = self.laptop.app("Notes")
        self.laptop.set_dock(notes)
        self.laptop.sync()
        self.assertEqual(
            self.laptop.get_repo_file("dock.json"),
            {"persistent-apps": [notes], "persistent-others": []},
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
