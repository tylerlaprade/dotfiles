from __future__ import annotations

import io
import json
import os
import plistlib
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import override
from unittest import mock

from tests.lib.settings_mac import SettingsHome

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))
import review_settings
import threeway


class ReviewTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            mock.patch.object(
                threeway, "BASE_DIR", self.home / ".local/state/dotfiles-sync"
            )
        )
        self.setup = self.home / "Code/dotfiles/scripts/setup"
        self.setup.mkdir(parents=True, exist_ok=True)

    def test_new_container_fields_are_reported_without_values_or_identifiers(
        self,
    ) -> None:
        domain = "org.example.editor"
        path = (
            self.home
            / "Library/Containers"
            / domain
            / "Data/Library/Preferences"
            / f"{domain}.plist"
        )
        path.parent.mkdir(parents=True)
        _ = path.write_bytes(
            plistlib.dumps(
                {
                    "fontSize": 12,
                    "theme": "private",
                    "lastLaunch": True,
                    "themeToken": "private",
                    "shortcutId": "private",
                    "font.123456": 3,
                }
            )
        )
        rows = review_settings.inventory(self.home, self.setup, [(domain, "Editor")])
        self.assertEqual(
            rows,
            {f"{domain}  fontSize  untracked int", f"{domain}  theme  untracked str"},
        )

    def test_only_a_named_difference_with_a_reason_is_accepted(self) -> None:
        manifest = self.setup / "app-settings.conf"
        row = "com.example.Editor  sound  differs from shared copy"
        rows = {row, "com.example.Editor  launch  differs from shared copy"}
        manifest.write_text("local com.example.Editor sound,volume silent machine\n")
        self.assertEqual(
            review_settings.unresolved(
                rows | {"com.example.Editor  volume  untracked int"}, manifest
            ),
            rows - {row},
        )
        manifest.write_text("local com.example.Editor sound\n")
        with self.assertRaises(ValueError):
            review_settings.unresolved(rows, manifest)

    def test_container_value_that_matches_a_missing_base_field_is_not_a_difference(
        self,
    ) -> None:
        domain = "com.apple.Preview"
        key = "PVMarkupToolbarVisibleForImages"
        state = threeway.BASE_DIR / "macos-defaults"
        state.mkdir(parents=True)
        (state / f"{domain}.json").write_text(
            json.dumps({"live": {}, "repo": {key: {"type": "bool", "value": True}}})
        )
        prefs = (
            self.home
            / "Library/Containers"
            / domain
            / "Data/Library/Preferences"
            / f"{domain}.plist"
        )
        prefs.parent.mkdir(parents=True)
        regular = self.home / "Library/Preferences" / f"{domain}.plist"
        regular.parent.mkdir(parents=True)
        regular.write_bytes(plistlib.dumps({key: True}))
        prefs.write_bytes(plistlib.dumps({}))
        self.assertEqual(review_settings.differences(threeway.BASE_DIR), set())
        prefs.write_bytes(plistlib.dumps({key: True}))
        self.assertEqual(review_settings.differences(threeway.BASE_DIR), set())
        prefs.write_bytes(plistlib.dumps({key: False}))
        self.assertEqual(
            review_settings.differences(threeway.BASE_DIR),
            {f"{domain}  {key}  differs from shared copy"},
        )

    def test_app_wait_is_visible_after_a_week(self) -> None:
        marker = threeway.BASE_DIR / "waiting/Discord"
        marker.parent.mkdir(parents=True)
        marker.touch()
        self.assertEqual(review_settings.pending(self.home), set())
        os.utime(marker, (1, 1))
        self.assertIn(
            "Discord  waiting at least seven days for app to close",
            review_settings.pending(self.home),
        )

    def test_differences_stay_visible_after_review_and_only_new_candidates_reappear(
        self,
    ) -> None:
        state = threeway.BASE_DIR
        record = state / "private/Example.json"
        record.parent.mkdir(parents=True)
        _ = record.write_text(
            json.dumps({"live": {"showToolbar": True}, "repo": {"showToolbar": False}})
        )
        rows = review_settings.differences(state)
        self.assertEqual(rows, {"Example  showToolbar  differs from shared copy"})
        with redirect_stdout(io.StringIO()):
            review_settings.report(rows | {"Reviewed"}, reviewed=True)
        with redirect_stdout(io.StringIO()) as output:
            review_settings.report(rows | {"Reviewed"}, reviewed=False)
            self.assertEqual(
                output.getvalue(), "Example  showToolbar  differs from shared copy\n"
            )
            output.seek(0)
            output.truncate()
            review_settings.report(rows | {"Another"}, reviewed=False)
            self.assertEqual(
                output.getvalue(),
                "Another\nExample  showToolbar  differs from shared copy\n",
            )
