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
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "sync" / "trust-brew-taps.sh"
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
    repo: Path
    path: str

    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        bin_folder = self.state / "bin"
        bin_folder.mkdir()
        brew = bin_folder / "brew"
        brew.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -I -c \'{BREW}\' "{self.state}" "$@"\n'
        )
        brew.chmod(0o755)
        self.path = f"{bin_folder}:/usr/bin:/bin:/usr/sbin"
        (self.state / "trust.json").write_text(
            json.dumps(
                {
                    "trustedtaps": ["tylerlaprade/tap", "withgraphite/tap"],
                    "trustedformulae": ["clerk/stable/clerk"],
                }
            )
        )
        (self.state / "taps").write_text(
            "clerk/stable\nfilosottile/musl-cross\ngetsentry/tools\ntyler/pins\ntylerlaprade/tap\nwithgraphite/tap\n"
        )
        (self.state / "formulae").write_text(
            "git\nclerk/stable/clerk\nfilosottile/musl-cross/musl-cross\ngetsentry/tools/sentry\ntylerlaprade/tap/claude-title\nwithgraphite/tap/graphite\n"
        )
        (self.state / "casks").write_text("alt-tab\ntyler/pins/alt-tab\n")
        self.repo = self.state / "dotfiles"
        scripts = self.repo / "scripts" / "bin"
        scripts.mkdir(parents=True)
        (scripts / "machine-role.sh").write_text("#!/bin/sh\necho personal\n")
        (scripts / "agent-ledger").write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{self.state}/filed"\necho filed >> "{self.state}/filings"\n'
        )
        for script in scripts.iterdir():
            script.chmod(0o755)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.commit_brewfile(
            'tap "tylerlaprade/tap"\nbrew "git"\nbrew "steipete/tap/peekaboo"\ncask "alt-tab"\n'
        )

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.repo), *arguments], check=True, capture_output=True
        )

    def commit_brewfile(self, text: str) -> None:
        (self.repo / "Brewfile").write_text(text)
        self.git("add", "Brewfile")
        self.git("commit", "--quiet", "-m", "Brewfile")

    def run_script(self) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [str(SCRIPT)],
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "PATH": self.path,
                "HOME": str(self.state),
                "DOTFILES_DIR": str(self.repo),
            },
            check=False,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result

    def lines(self, name: str) -> list[str]:
        path = self.state / name
        return path.read_text().splitlines() if path.exists() else []

    def test_it_trusts_own_taps_whole_and_only_what_the_brewfile_names_from_others(
        self,
    ) -> None:
        said = self.run_script().stdout
        self.assertEqual(
            self.lines("calls"),
            ["trust --tap tyler/pins", "trust --formula steipete/tap/peekaboo"],
        )
        self.assertIn(
            "Not trusted, since no committed Brewfile names it: formula filosottile/musl-cross/musl-cross",
            said,
        )
        self.assertIn(
            "Not trusted, since no committed Brewfile names it: formula getsentry/tools/sentry",
            said,
        )

    def test_an_unlisted_install_is_filed_to_the_ledger_once(self) -> None:
        self.run_script()
        self.run_script()
        self.assertEqual(self.lines("filings"), ["filed"])
        filed = "\n".join(self.lines("filed"))
        self.assertIn(
            "formula filosottile/musl-cross/musl-cross\nformula getsentry/tools/sentry",
            filed,
        )
        self.assertNotIn("graphite", filed)

    def test_a_second_run_trusts_nothing_more(self) -> None:
        self.run_script()
        before = self.lines("calls")
        self.run_script()
        self.assertEqual(self.lines("calls"), before)

    def test_only_a_committed_brewfile_line_brings_trust(self) -> None:
        listed = 'tap "tylerlaprade/tap"\nbrew "filosottile/musl-cross/musl-cross"\n'
        (self.repo / "Brewfile").write_text(listed)
        self.run_script()
        self.assertNotIn(
            "trust --formula filosottile/musl-cross/musl-cross", self.lines("calls")
        )
        self.commit_brewfile(listed)
        self.run_script()
        self.assertIn(
            "trust --formula filosottile/musl-cross/musl-cross", self.lines("calls")
        )

    def test_each_outside_tap_is_named_in_full_so_a_fresh_mac_trusts_it(self) -> None:
        listed = "".join(
            path.read_text() for path in sorted(REPOSITORY.glob("Brewfile*"))
        )
        own = next(
            line
            for line in SCRIPT.read_text().splitlines()
            if line.startswith("own_taps=")
        )
        for line in listed.splitlines():
            if line.startswith("tap ") and (tap := line.split('"')[1]) not in own:
                self.assertRegex(listed, rf'(?m)^(brew|cask) "{tap}/')


if __name__ == "__main__":
    unittest.main()
