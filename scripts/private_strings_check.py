#!/opt/homebrew/bin/python3
"""Usage: private_strings_check MESSAGE_FILE

Refuses an agent commit to a public GitHub repository when its message, the lines its staged diff adds or the name of a
file it adds or renames hold a private string, because all of them are public once pushed. private-strings-check.sh, Git's commit-msg hook for every repository
(hook.private-strings-check in .gitconfig), runs it for agent commits only, the ones carrying an Agent-Session or
Agent-Harness trailer.

A repository is public when its origin is on github.com and `gh api repos/OWNER/REPO` does not say it is private, so a
repository with no GitHub origin is never checked, and one whose visibility cannot be read is checked. The strings are
the ones private-strings.py finds, read from $PRIVATE_STRINGS_FOLDER, which is ~/Code/dotfiles-private, without those
its private-strings-allowed.txt allows this repository. The trailers hooks add (Agent-*, Co-Authored-By, Claude-Session)
are not scanned. The refusal names each file and line, or the commit message and its line, and never prints the string: a file name shows … in its place.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Protocol, cast

ORIGIN = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")
FINDER = Path(__file__).resolve().parent / "sync" / "private-strings.py"
DEFAULT_PRIVATE_FOLDER = Path.home() / "Code" / "dotfiles-private"
MESSAGE_NAME = "commit message"
TRAILER = re.compile(
    r"(?:Agent-(?:Session|Harness|Lead|Review)|Co-Authored-By|Claude-Session): "
)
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


def new_file_names() -> list[str]:
    staged = run("git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACR")
    return [name for name in staged.stdout.split("\0") if name != ""]


def message_lines(message_file: Path) -> list[tuple[str, int, str]]:
    return [
        (MESSAGE_NAME, number, line)
        for number, line in enumerate(
            message_file.read_text(errors="replace").splitlines(), start=1
        )
        if TRAILER.match(line) is None
    ]


class Finder(Protocol):
    def private_strings(
        self, repo: Path, private: Path, slug: str
    ) -> list[str] | None: ...

    def matcher(self, term: str) -> re.Pattern[str]: ...

    def lines_added(
        self, repo: Path, *selection: str
    ) -> list[tuple[str, int, str]]: ...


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

    def without_private_strings(name: str) -> str:
        for matcher in matchers:
            name = matcher.sub("…", name)
        return name

    hits = [
        f"  the file name {without_private_strings(name)}"
        for name in new_file_names()
        if any(matcher.search(name) is not None for matcher in matchers)
    ] + [
        f"  {without_private_strings(path)}:{number}"
        for path, number, line in [
            *message_lines(Path(sys.argv[1])),
            *finder.lines_added(repo, "--cached"),
        ]
        if any(matcher.search(line) is not None for matcher in matchers)
    ]
    if len(hits) > 0:
        print(
            f"private-strings-check: {slug} is public, and a private string is in:",
            *hits,
            "Take it out of the commit message, the staged lines and the file names. All of them are public once pushed.",
            sep="\n",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
