#!/opt/homebrew/bin/python3
"""Usage: mac-work.py BEFORE COMMIT

Says what a push that moved a branch from BEFORE to COMMIT needs from a Mac on GitHub, as step outputs: offline_mac is
true when it changes a file the setup of a Mac may use, and tests names the Mac tests that cover what its commits made
without our git hooks change, since no Mac ran those before the push. The commit hook adds an Agent-Harness line to
each commit it sees. The daily syncs and merges carry no such line, and no test covers the data they change. With no
BEFORE, as on a new branch, the push is everything the default branch lacks, and a run started by hand needs the
offline Mac check.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "offline-mac"))

from setup_files import needs_the_check

ROOT = Path(__file__).resolve().parents[2]
ARGUMENTS = ("BEFORE", "COMMIT")
USAGE_ERROR = 2
HOOKED = "Agent-Harness:"


def output(*command: str | Path, given: str = "") -> str:
    return subprocess.run(
        command, input=given, capture_output=True, text=True, check=True, cwd=ROOT
    ).stdout


def is_ancestor(older: str, newer: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", older, newer],
            capture_output=True,
            check=False,
            cwd=ROOT,
        ).returncode
        == 0
    )


def mac_tests(pushed: str, commit: str) -> list[str]:
    unhooked = output(
        "git",
        "log",
        "--no-renames",
        "--name-only",
        "--format=",
        f"--grep=^{HOOKED}",
        "--invert-grep",
        pushed,
    )
    covering = output(
        sys.executable,
        ROOT / "scripts/push-tests.py",
        "--covering",
        "dotfiles",
        commit,
        given=unhooked,
    ).split()
    needs_mac = output(ROOT / "scripts/ci/run-tests.sh", "--needs-mac").split()
    return [test for test in covering if test in needs_mac]


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    before, commit = sys.argv[1:]
    by_hand = before == ""
    if by_hand or not is_ancestor(before, commit):
        before = output("git", "merge-base", "origin/HEAD", commit).strip()
    pushed = f"{before}..{commit}"
    changed = output(
        "git", "diff", "--no-renames", "--name-only", before, commit
    ).splitlines()
    setup = [path for path in changed if needs_the_check(path)]
    print(f"offline_mac={str(by_hand or len(setup) > 0).lower()}")
    print(f"tests={' '.join(mac_tests(pushed, commit))}")
    print(f"The setup may use: {' '.join(setup)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
