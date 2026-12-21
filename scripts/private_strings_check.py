#!/opt/homebrew/bin/python3
"""Usage: private_strings_check MESSAGE_FILE

Refuses an agent commit to a public GitHub repository when its message or the lines its staged diff adds hold a private
string, because both are public once pushed. private-strings-check.sh, Git's commit-msg hook for every repository
(hook.private-strings-check in .gitconfig), runs it for agent commits only, the ones carrying an Agent-Session or
Agent-Harness trailer.

A repository is public when its origin is on github.com and `gh api repos/OWNER/REPO` does not say it is private, so a
repository with no GitHub origin is never checked, and one whose visibility cannot be read is checked. The strings are
the ones private-strings.py finds, read from $PRIVATE_STRINGS_FOLDER, which is ~/Code/dotfiles-private, without those
its private-strings-allowed.txt allows this repository. The trailers hooks add (Agent-*, Co-Authored-By, Claude-Session)
are not scanned. The refusal names each file and line, or the commit message and its line, and never prints the string.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Protocol, cast

HUNK = re.compile(r"^@@ -\S+ \+(\d+)")
ORIGIN = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")
FINDER = Path(__file__).resolve().parent / "sync" / "private-strings.py"
DEFAULT_PRIVATE_FOLDER = Path.home() / "Code" / "dotfiles-private"
MESSAGE_NAME = "commit message"
UNSCANNED_PREFIXES = ("#", "Agent-", "Co-Authored-By:", "Claude-Session:")
ARGUMENT_COUNT = 2


def run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, capture_output=True, text=True, errors="replace", check=False
    )


def origin_slug() -> str | None:
    origin = run("git", "config", "--get", "remote.origin.url").stdout.strip()
    found = ORIGIN.search(origin)
    return None if found is None else f"{found[1]}/{found[2]}"


def is_private(slug: str) -> bool:
    visibility = run("gh", "api", f"repos/{slug}", "--jq", ".private")
    return visibility.returncode == 0 and visibility.stdout.strip() == "true"


def staged_added_lines() -> list[tuple[str, int, str]]:
    diff = run("git", "diff", "--cached", "--no-ext-diff", "--no-color", "-U0")
    lines: list[tuple[str, int, str]] = []
    path = ""
    number = 0
    in_hunk = False
    for line in diff.stdout.splitlines():
        hunk = HUNK.match(line)
        if line.startswith("diff --git "):
            in_hunk = False
        elif hunk is not None:
            number = int(hunk[1])
            in_hunk = True
        elif not in_hunk and line.startswith("+++ b/"):
            path = line[len("+++ b/") :]
        elif in_hunk and line.startswith("+"):
            lines.append((path, number, line[1:]))
            number += 1
    return lines


def message_lines(message_file: Path) -> list[tuple[str, int, str]]:
    return [
        (MESSAGE_NAME, number, line)
        for number, line in enumerate(
            message_file.read_text(errors="replace").splitlines(), start=1
        )
        if not line.startswith(UNSCANNED_PREFIXES)
    ]


class Finder(Protocol):
    def private_strings(
        self, repo: Path, private: Path, slug: str
    ) -> list[str] | None: ...

    def matcher(self, term: str) -> re.Pattern[str]: ...


def load_finder() -> Finder:
    spec = importlib.util.spec_from_file_location("private_strings_finder", FINDER)
    if spec is None or spec.loader is None:
        raise SystemExit(f"private_strings_check: cannot load {FINDER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Finder", module)


def main() -> None:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise SystemExit("usage: private_strings_check MESSAGE_FILE")
    slug = origin_slug()
    if slug is None or is_private(slug):
        return
    repo = Path(run("git", "rev-parse", "--show-toplevel").stdout.strip())
    private = Path(os.environ.get("PRIVATE_STRINGS_FOLDER", DEFAULT_PRIVATE_FOLDER))
    finder = load_finder()
    strings = finder.private_strings(repo, private, slug)
    if strings is None:
        raise SystemExit(
            f"private_strings_check: {private} has no private-strings.txt and hex/vocabulary.json, so this commit to the public {slug} cannot be checked."
        )
    matchers = [finder.matcher(string) for string in strings]
    hits = [
        f"  {path}:{number}"
        for path, number, line in [
            *message_lines(Path(sys.argv[1])),
            *staged_added_lines(),
        ]
        if any(matcher.search(line) is not None for matcher in matchers)
    ]
    if len(hits) > 0:
        print(
            f"private-strings-check: {slug} is public, and a private string is in:",
            *hits,
            "Take it out of the commit message and the staged lines. The commit message and the code are public once pushed.",
            sep="\n",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
