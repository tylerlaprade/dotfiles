#!/opt/homebrew/bin/python3
"""Finds private strings in the lines that committing these files would add to the public dotfiles repo.

The daily sync runs it before each Mac commits the settings files the syncs wrote, because nobody reads those commits
before they are pushed. A private string is a line of dotfiles-private's private-strings.txt, or a term of
Hex's vocabulary that neither the public repo's last commit nor its pushed default branch already uses: a name added to the vocabulary is private
from the start, while a product name the repo already uses passes. A string matches as a whole word in any case, and
a hyphen counts as part of a word, so "Quillon" does not match "quillon-label". A line "OWNER/REPO STRING" in
dotfiles-private's private-strings-allowed.txt lets that one GitHub repository use a listed string, such as a name an
app is called after. Only the check of agent commits names its repository, so the sync allows none.

  private-strings.py REPO PRIVATE PATH...

Prints each hit as PATH:LINE: STRING, and exits 1 when there is one, 0 when there is none, and 2 when it cannot read
the private lists.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import cast

HUNK = re.compile(r"^@@ -\S+ \+(\d+)")
NAME_ESCAPE = re.compile(r"\\(?:[0-7]{3}|.)")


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


@cache
def public_commits(repo: Path) -> tuple[str, ...]:
    return tuple(
        commit
        for commit in ("HEAD", "refs/remotes/origin/HEAD")
        if git(repo, "rev-parse", "--verify", "--quiet", commit).returncode == 0
    )


def already_public(repo: Path, term: str) -> bool:
    commits = public_commits(repo)
    if len(commits) == 0:
        return False
    found = git(repo, "grep", "-I", "-i", "-F", "-h", "-e", term, *commits, "--")
    if found.returncode not in {0, 1}:
        raise SystemExit(f"git grep in {repo}: {found.stderr.strip()}")
    whole_word = matcher(term)
    return any(
        whole_word.search(line) is not None for line in found.stdout.splitlines()
    )


def allowed_in(slug: str, private: Path) -> set[str]:
    allowed = private / "private-strings-allowed.txt"
    if not allowed.is_file():
        return set()
    entries = [line.split(maxsplit=1) for line in allowed.read_text().splitlines()]
    return {
        entry[1].strip()
        for entry in entries
        if len(entry) > 1 and entry[0].casefold() == slug.casefold()
    }


def private_strings(repo: Path, private: Path, slug: str = "") -> list[str] | None:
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
    allowed = allowed_in(slug, private)
    return [string for string in strings if string not in allowed]


def file_name(header: str) -> str:
    name = header.removeprefix("+++ ").removesuffix("\t")
    if name.startswith('"'):
        name = NAME_ESCAPE.sub(
            lambda escape: escape[0].encode().decode("unicode_escape"), name[1:-1]
        )
    return name.removeprefix("b/")


def lines_added(repo: Path, *selection: str) -> list[tuple[str, int, str]]:
    diff = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "-U0",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            *selection,
        ],
        capture_output=True,
        check=False,
    )
    if diff.returncode != 0:
        raise SystemExit(
            f"git diff in {repo}: {diff.stderr.decode(errors='replace').strip()}"
        )
    lines: list[tuple[str, int, str]] = []
    path = ""
    number = 0
    in_hunk = False
    for line in diff.stdout.decode(errors="replace").split("\n"):
        hunk = HUNK.match(line)
        if line.startswith("diff --git "):
            in_hunk = False
        elif hunk is not None:
            number = int(hunk[1])
            in_hunk = True
        elif not in_hunk and line.startswith("+++ "):
            path = file_name(line)
        elif in_hunk and line.startswith("+"):
            lines.append((path, number, line[1:]))
            number += 1
    return lines


def added_lines(repo: Path, path: str) -> list[tuple[int, str]]:
    if git(repo, "ls-files", "--error-unmatch", "--", path).returncode != 0:
        return list(
            enumerate((repo / path).read_text(errors="replace").splitlines(), start=1)
        )
    return [(number, line) for _, number, line in lines_added(repo, "HEAD", "--", path)]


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
