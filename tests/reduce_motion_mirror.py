# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import cast, final

DEFAULTS = Path(__file__).resolve().parents[1] / "scripts" / "setup" / "macos-defaults"


def entry_value(domain: str, key: str) -> object:
    entries = cast(
        "dict[str, dict[str, object]]",
        json.loads((DEFAULTS / f"{domain}.json").read_text()),
    )
    return entries[key]["value"] if key in entries else None


@final
class ReduceMotionMirrorTest(unittest.TestCase):
    def test_universalaccess_mirrors_the_accessibility_setting(self) -> None:
        accessibility = entry_value("com.apple.Accessibility", "ReduceMotionEnabled")
        universalaccess = entry_value("com.apple.universalaccess", "reduceMotion")
        self.assertEqual(
            universalaccess,
            accessibility == 1,
            "universalaccessd copies reduceMotion over ReduceMotionEnabled whenever it restarts, so both must be set",
        )


if __name__ == "__main__":
    unittest.main()
