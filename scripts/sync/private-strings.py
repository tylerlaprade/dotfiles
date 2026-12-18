#!/opt/homebrew/bin/python3
"""Finds private strings in the lines that committing these files would add to the public dotfiles repo.

The daily sync runs it before each Mac commits the settings files the syncs wrote, because nobody reads those commits
before they are pushed. A private string is a line of dotfiles-private's private-strings.txt, or a term of
Hex's vocabulary that the public repo's last commit does not already use: a name added to the vocabulary is private
from the start, while a product name the repo already uses passes. A string matches as a whole word in any case, and
a hyphen counts as part of a word, so "Quillon" does not match "quillon-label".

  private-strings.py REPO PRIVATE PATH...

Prints each hit as PATH:LINE: STRING, and exits 1 when there is one, 0 when there is none, and 2 when it cannot read
the private lists.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import cast

HUNK = re.compile(r"^@@ -\S+ \+(\d+)")


def matcher(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){re.escape(term)}(?![\w-])", re.IGNORECASE)


def git(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )


def already_public(repo: Path, term: str) -> bool:
    if git(repo, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        return False
    found = git(repo, "grep", "-I", "-i", "-F", "-h", "-e", term, "HEAD", "--")
    if found.returncode not in {0, 1}:
        raise SystemExit(f"git grep in {repo}: {found.stderr.strip()}")
    whole_word = matcher(term)
    return any(
        whole_word.search(line) is not None for line in found.stdout.splitlines()
    )


def private_strings(repo: Path, private: Path) -> list[str] | None:
    listed = private / "private-strings.txt"
    vocabulary_path = private / "hex" / "vocabulary.json"
    if not listed.is_file() or not vocabulary_path.is_file():
        return None
    strings = [
        line.strip()
        for line in listed.read_text().splitlines()
        if line.strip() != "" and not line.startswith("#")
    ]
    vocabulary: object = json.loads(vocabulary_path.read_text())
    if not isinstance(vocabulary, dict):
        return None
    terms = [
        term
        for term in cast("dict[object, object]", vocabulary)
        if isinstance(term, str)
    ]
    strings += [
        term for term in terms if term not in strings and not already_public(repo, term)
    ]
    return strings


def added_lines(repo: Path, path: str) -> list[tuple[int, str]]:
    if git(repo, "ls-files", "--error-unmatch", "--", path).returncode != 0:
        return list(
            enumerate((repo / path).read_text(errors="replace").splitlines(), start=1)
        )
    diff = git(repo, "diff", "--no-ext-diff", "--no-color", "-U0", "HEAD", "--", path)
    lines: list[tuple[int, str]] = []
    number = 0
    in_hunk = False
    for line in diff.stdout.splitlines():
        hunk = HUNK.match(line)
        if hunk is not None:
            number = int(hunk[1])
            in_hunk = True
        elif line.startswith("diff --git "):
            in_hunk = False
        elif in_hunk and line.startswith("+"):
            lines.append((number, line[1:]))
            number += 1
    return lines


def main() -> None:
    match sys.argv[1:]:
        case [repo_argument, private_argument, *paths]:
            repo = Path(repo_argument)
            private = Path(private_argument)
        case _:
            raise SystemExit("usage: private-strings.py REPO PRIVATE PATH...")
    strings = private_strings(repo, private)
    if strings is None:
        print(
            f"{private} has no private-strings.txt and hex/vocabulary.json to check against.",
            file=sys.stderr,
        )
        sys.exit(2)
    matchers = [(string, matcher(string)) for string in strings]
    hits = [
        f"{path}:{number}: {string}"
        for path in paths
        for number, line in added_lines(repo, path)
        for string, whole_word in matchers
        if whole_word.search(line) is not None
    ]
    for hit in hits:
        print(hit)
    sys.exit(1 if len(hits) > 0 else 0)


if __name__ == "__main__":
    main()
