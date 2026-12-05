"""Runs trust-brew-taps.sh against a stand-in brew that keeps its trust list in a scratch folder."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync" / "trust-brew-taps.sh"
BREW = """
import json, sys
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
trust = json.loads((state / "trust.json").read_text())
if arguments == ["trust", "--json=v1"]:
    print(json.dumps(trust))
elif arguments[:1] == ["trust"]:
    kind = {"--tap": "trustedtaps", "--formula": "trustedformulae", "--cask": "trustedcasks"}[arguments[1]]
    trust.setdefault(kind, []).append(arguments[2])
    (state / "trust.json").write_text(json.dumps(trust))
    with (state / "calls").open("a") as calls:
        calls.write(" ".join(arguments) + "\\n")
elif arguments == ["tap"]:
    print((state / "taps").read_text(), end="")
elif arguments == ["list", "--formula", "--full-name"]:
    print((state / "formulae").read_text(), end="")
elif arguments == ["list", "--cask", "--full-name"]:
    print((state / "casks").read_text(), end="")
else:
    sys.exit(f"unexpected brew {arguments}")
"""


class TrustBrewTapsTest(unittest.TestCase):
    state: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        bin_folder = self.state / "bin"
        bin_folder.mkdir()
        brew = bin_folder / "brew"
        brew.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I -c \'{BREW}\' "{self.state}" "$@"\n')
        brew.chmod(0o755)
        self.path = f"{bin_folder}:/usr/bin:/bin"
        (self.state / "trust.json").write_text(
            json.dumps({"trustedtaps": ["tylerlaprade/tap", "withgraphite/tap"], "trustedformulae": ["clerk/stable/clerk"]})
        )
        (self.state / "taps").write_text("clerk/stable\nfilosottile/musl-cross\ngetsentry/tools\ntyler/pins\ntylerlaprade/tap\nwithgraphite/tap\n")
        (self.state / "formulae").write_text(
            "git\nclerk/stable/clerk\nfilosottile/musl-cross/musl-cross\ngetsentry/tools/sentry\ntylerlaprade/tap/claude-title\nwithgraphite/tap/graphite\n"
        )
        (self.state / "casks").write_text("alt-tab\ntyler/pins/alt-tab\n")
        (self.state / "Brewfile").write_text('tap "tylerlaprade/tap"\nbrew "git"\nbrew "steipete/tap/peekaboo"\ncask "alt-tab"\n')

    def run_script(self) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [str(SCRIPT), str(self.state / "Brewfile")],
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": self.path},
            check=False,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result

    def calls(self) -> list[str]:
        calls = self.state / "calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def test_it_trusts_own_taps_whole_and_each_other_item_by_itself(self) -> None:
        self.run_script()
        self.assertEqual(
            self.calls(),
            [
                "trust --tap tyler/pins",
                "trust --formula steipete/tap/peekaboo",
                "trust --formula filosottile/musl-cross/musl-cross",
                "trust --formula getsentry/tools/sentry",
            ],
        )

    def test_a_second_run_trusts_nothing_more(self) -> None:
        self.run_script()
        before = self.calls()
        self.assertEqual(self.run_script().stdout, "")
        self.assertEqual(self.calls(), before)


if __name__ == "__main__":
    unittest.main()
