# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs install-rex.sh against a scratch Applications folder, with the download and Apple's tools faked."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/setup/install-rex.sh"
FEED = """<item>
<sparkle:version>7</sparkle:version>
<enclosure url="https://example.com/Rex-7.dmg" />
</item>
"""
FAKES = {
    "curl": """case "$*" in *appcast*) cat "$FEED" ;; esac""",
    "hdiutil": """if [ "$1" = attach ]; then
  while [ "$1" != -mountpoint ]; do shift; done
  mkdir -p "$2/Rex.app/Contents"
  echo one >"$2/Rex.app/Contents/first"
  echo two >"$2/Rex.app/Contents/second"
fi""",
    "codesign": """echo TeamIdentifier=AG92C3PT77 >&2""",
    "spctl": "",
    "ditto": """if [ -f "$INTERRUPT" ]; then
  mkdir -p "$2/Contents"
  cp "$1/Contents/first" "$2/Contents/"
  kill -TERM $PPID
  exit 1
fi
cp -R "$1" "$2"
""",
}


@final
class InstallRexTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.applications = self.root / "Applications"
        self.applications.mkdir()
        self.interrupt = self.root / "interrupt"
        fakes = self.root / "bin"
        fakes.mkdir()
        for name, body in FAKES.items():
            (fakes / name).write_text(f"#!/bin/sh\n{body}\n")
            (fakes / name).chmod(0o755)
        (self.root / "feed").write_text(FEED)
        self.script = self.root / "install-rex.sh"
        self.script.write_text(
            SCRIPT.read_text().replace("/Applications", str(self.applications))
        )

    def install(self) -> int:
        return subprocess.run(
            ["/bin/bash", str(self.script)],
            capture_output=True,
            check=False,
            env={
                "PATH": f"{self.root / 'bin'}:/usr/bin:/bin",
                "FEED": str(self.root / "feed"),
                "INTERRUPT": str(self.interrupt),
                "TMPDIR": tempfile.gettempdir(),
            },
        ).returncode

    def installed(self) -> list[str]:
        return sorted(
            path.relative_to(self.applications).as_posix()
            for path in self.applications.rglob("*")
            if path.is_file()
        )

    def test_a_copy_cut_off_partway_is_installed_whole_by_the_next_run(self) -> None:
        self.interrupt.touch()
        self.assertNotEqual(self.install(), 0)
        self.assertFalse((self.applications / "Rex.app").exists())
        self.interrupt.unlink()
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.installed(), ["Rex.app/Contents/first", "Rex.app/Contents/second"]
        )
        self.assertEqual(
            [path.name for path in self.applications.iterdir()], ["Rex.app"]
        )


if __name__ == "__main__":
    unittest.main()
