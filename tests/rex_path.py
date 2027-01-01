"""Runs rex-path in a scratch home outside Rex, with and without a server's own copy of rex."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REX_PATH = Path(__file__).resolve().parents[1] / "scripts/bin/rex-path.sh"
SERVER_COPY = (
    "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current"
    "/Rex Server.app/Contents/MacOS/rex"
)
APP = "Rex.app"
APP_COPY = f"{APP}/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"


@final
class RexPathTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.home / "bin"
        self.program(self.bin / "osascript", f"echo '{self.home / APP}'")
        self.app_copy = self.program(self.home / APP_COPY)

    def program(self, path: Path, body: str = "") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)
        return path

    def found(self) -> str:
        return subprocess.run(
            [REX_PATH],
            env={"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_the_servers_own_copy_comes_before_the_apps(self) -> None:
        server_copy = self.program(self.home / SERVER_COPY)
        self.assertEqual(self.found(), str(server_copy))

    def test_the_apps_copy_serves_a_mac_without_a_server(self) -> None:
        self.assertEqual(self.found(), str(self.app_copy))


if __name__ == "__main__":
    unittest.main()
