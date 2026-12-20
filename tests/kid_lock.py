# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar, cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
CONFIG = REPOSITORY / ".config/kanata/kanata.kbd"
KANATA = Path("/opt/homebrew/bin/kanata")
SIMULATORS = Path.home() / ".local/state/kanata-sim"
SIMULATOR_NAME = "kanata_simulated_input"
KANATA_SOURCE = "https://github.com/jtroo/kanata"
LOCK_THEN_UNLOCK = (
    "d:lsft t:50 d:rsft t:50 d:k t:50 u:k t:50 u:rsft t:50 u:lsft t:200 "
    "d:esc t:50 u:esc t:50 d:a t:50 u:a t:200 "
    "d:lsft t:50 d:k t:50 u:k t:50 u:lsft t:200 "
    "d:a t:50 u:a t:50"
)
UNLOCK_ALIAS = "(on-press tap-vkey vk-base) break\n    () k break\n  )\n  kid-bspc"
LOCK_ALIAS = "(on-press tap-vkey vk-kid) break"
type Event = dict[str, str | int]


def installed_version() -> str:
    said = subprocess.run(
        [KANATA, "--version"], capture_output=True, text=True, check=True
    ).stdout
    return said.split()[1]


def simulator() -> Path:
    version = installed_version()
    root = SIMULATORS / version
    built = root / "bin" / SIMULATOR_NAME
    if not built.is_file():
        _ = subprocess.run(
            [
                "cargo",
                "install",
                "--locked",
                "--git",
                KANATA_SOURCE,
                "--tag",
                f"v{version}",
                "--root",
                str(root),
                "kanata-sim",
            ],
            check=True,
        )
    return built


def replay(config: str) -> list[Event]:
    with tempfile.TemporaryDirectory() as folder:
        config_file = Path(folder) / "kanata.kbd"
        sequence_file = Path(folder) / "sequence.txt"
        _ = config_file.write_text(config)
        _ = sequence_file.write_text(LOCK_THEN_UNLOCK)
        shown = subprocess.run(
            [
                simulator(),
                "--cfg",
                config_file,
                "--sim",
                sequence_file,
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    return cast("list[Event]", json.loads(shown[shown.index("{") :])["events"])


def layer_changes(events: list[Event]) -> list[tuple[str | int, str | int]]:
    return [
        (event["from"], event["to"]) for event in events if event["type"] == "layer"
    ]


def typed_keys(events: list[Event]) -> list[str | int]:
    return [
        event["key"]
        for event in events
        if event["type"] == "output" and event["action"] == "press"
    ]


def check_lock_cycle(events: list[Event]) -> None:
    changes = layer_changes(events)
    if changes != [("base", "kid"), ("kid", "base")]:
        raise AssertionError(f"layer changes were {changes}")
    typed_after_the_lock = typed_keys(events)[2:]
    if typed_after_the_lock != ["a", "a"]:
        raise AssertionError(f"keys typed after the shifts were {typed_after_the_lock}")
    escape_presses = [
        event for event in events if event["type"] == "output" and event["key"] == "esc"
    ]
    if len(escape_presses) > 0:
        raise AssertionError("Escape got through the lock")


@final
class KidLockTest(unittest.TestCase):
    config: ClassVar[str]

    @override
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = CONFIG.read_text()

    def test_both_shifts_and_k_lock_blocking_escape_not_a_and_one_shift_and_k_unlock(
        self,
    ) -> None:
        check_lock_cycle(replay(self.config))

    def test_a_broken_unlock_alias_fails_the_replay(self) -> None:
        self.assertIn(UNLOCK_ALIAS, self.config)
        broken = self.config.replace(
            UNLOCK_ALIAS, UNLOCK_ALIAS.replace("vk-base", "vk-kid")
        )
        with self.assertRaises(AssertionError):
            check_lock_cycle(replay(broken))

    def test_a_broken_lock_alias_fails_the_replay(self) -> None:
        self.assertIn(LOCK_ALIAS, self.config)
        broken = self.config.replace(
            LOCK_ALIAS, LOCK_ALIAS.replace("vk-kid", "vk-base")
        )
        with self.assertRaises(AssertionError):
            check_lock_cycle(replay(broken))
