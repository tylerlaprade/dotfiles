from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Protocol, cast, override
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "claude-offers-seen.py"
SIGNED_IN: dict[str, object] = {
    "numStartups": 12,
    "theme": "auto",
    "oauthAccount": {"accountUuid": "account-1", "emailAddress": "someone@example.com"},
    "userID": "device-1",
    "projects": {"/Users/tyler/Code/x": {"allowedTools": ["Bash(ls)"]}},
}


class OffersSeen(Protocol):
    LOCK_WAIT_SECONDS: float

    def config_path(self) -> Path: ...

    def main(self) -> None: ...


def load_script() -> OffersSeen:
    spec = spec_from_file_location("claude_offers_seen", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("OffersSeen", module)


class ClaudeOffersSeen(unittest.TestCase):
    home: Path
    config: Path

    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.home / ".claude.json"

    def write(self, config: dict[str, object]) -> None:
        self.config.write_text(json.dumps(config, indent=2))
        self.config.chmod(0o600)

    def read(self) -> dict[str, object]:
        return cast("dict[str, object]", json.loads(self.config.read_text()))

    def run_script(self) -> subprocess.CompletedProcess[str]:
        environment = {
            key: value
            for key, value in os.environ.items()
            if key != "CLAUDE_CONFIG_DIR"
        }
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT)],
            env=environment | {"HOME": str(self.home)},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_marks_each_offer_and_keeps_everything_else(self) -> None:
        self.write(SIGNED_IN)
        result = self.run_script()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(
            self.read(),
            SIGNED_IN
            | {
                "hasSeenAutoDefaultNudge": True,
                "fullscreenUpsellSeenCount": 3,
                "lowerAutoWindowAskedOf": ["account-1"],
            },
        )
        self.assertEqual(list(self.read())[:5], list(SIGNED_IN))
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.config.with_name(".claude.json.lock").exists())
        self.assertEqual(
            sorted(path.name for path in self.home.iterdir()), [".claude.json"]
        )

    def test_the_autocompact_offer_is_marked_for_this_account_beside_others(
        self,
    ) -> None:
        self.write(
            SIGNED_IN
            | {"lowerAutoWindowAskedOf": ["account-0"], "fullscreenUpsellSeenCount": 5}
        )
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(
            self.read()["lowerAutoWindowAskedOf"], ["account-0", "account-1"]
        )
        self.assertEqual(self.read()["fullscreenUpsellSeenCount"], 5)

    def test_without_an_account_the_device_stands_in(self) -> None:
        self.write({"userID": "device-1"})
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.read()["lowerAutoWindowAskedOf"], ["device-1"])

    def test_a_marked_config_is_left_untouched(self) -> None:
        self.write(
            SIGNED_IN
            | {
                "hasSeenAutoDefaultNudge": True,
                "fullscreenUpsellSeenCount": 3,
                "lowerAutoWindowAskedOf": ["account-1"],
            }
        )
        before = self.config.stat()
        self.assertEqual(self.run_script().returncode, 0)
        after = self.config.stat()
        self.assertEqual(
            (before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns)
        )

    def test_before_claude_code_first_starts_it_creates_nothing(self) -> None:
        result = self.run_script()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_a_symlinked_config_is_written_through_its_link(self) -> None:
        real = self.home / "dotfiles.json"
        real.write_text(json.dumps(SIGNED_IN))
        self.config.symlink_to(real)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertTrue(self.config.is_symlink())
        self.assertIn('"hasSeenAutoDefaultNudge": true', real.read_text())

    def test_a_held_lock_leaves_the_file_as_it_is(self) -> None:
        self.write(SIGNED_IN)
        lock = self.home / ".claude.json.lock"
        lock.mkdir()
        script = load_script()
        with (
            mock.patch.object(script, "LOCK_WAIT_SECONDS", 0.2),
            mock.patch.object(script, "config_path", return_value=self.config),
            mock.patch("sys.argv", ["claude-offers-seen"]),
            self.assertRaises(SystemExit) as exited,
        ):
            script.main()
        self.assertIn("stayed held", str(exited.exception.code))
        self.assertEqual(self.read(), SIGNED_IN)
        self.assertTrue(lock.is_dir())


if __name__ == "__main__":
    unittest.main()
