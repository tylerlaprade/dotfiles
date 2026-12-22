#!/opt/homebrew/bin/python3
"""Usage: markdown-links.py [COMMIT]

Checks that each link in a commit's Markdown files to a file or heading of the same repository leads somewhere, and
names each that does not. COMMIT defaults to HEAD. Links to other sites are not followed.
"""

import posixpath
import re
import subprocess
import sys
from urllib.parse import unquote

FENCE = re.compile(r"^ {0,3}(```+|~~~+).*?^ {0,3}\1[`~]*\s*$", re.MULTILINE | re.DOTALL)
CODE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.DOTALL)
LINK = re.compile(r"\]\(\s*<?([^\s)>]+)>?(?:\s+[\"'(][^)]*)?\)")
REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)", re.MULTILINE)
ATTRIBUTE = re.compile(r"<(?:a|img|source)\b[^>]*?\b(?:href|src|srcset)=\"([^\"\s]+)")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
ANCHOR = re.compile(r"\b(?:id|name)=\"([^\"]+)\"")
ELSEWHERE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], check=True, capture_output=True, text=True
    ).stdout


def matches(pattern: re.Pattern[str], text: str) -> list[str]:
    return [str(match.group(1)) for match in pattern.finditer(text)]


def without_code(text: str) -> str:
    return CODE.sub("", FENCE.sub("", text))


def slug(heading: str) -> str:
    shown = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    return re.sub(r"[^\w\- ]", "", shown.lower()).replace(" ", "-")


def anchors(text: str) -> set[str]:
    found = set(matches(ANCHOR, text))
    seen: dict[str, int] = {}
    for heading in matches(HEADING, FENCE.sub("", text)):
        name = slug(heading)
        repeats = seen.get(name, 0)
        seen[name] = repeats + 1
        found.add(name if repeats == 0 else f"{name}-{repeats}")
    return found


def broken_links(commit: str) -> list[str]:
    files = set(git("ls-tree", "-r", "--name-only", "--full-tree", commit).splitlines())
    folders = {
        folder
        for file in files
        for folder in (
            file[:index] for index, letter in enumerate(file) if letter == "/"
        )
    }
    texts = {
        file: git("show", f"{commit}:{file}") for file in files if file.endswith(".md")
    }
    broken: list[str] = []
    for file, text in sorted(texts.items()):
        prose = without_code(text)
        links = [
            *matches(LINK, prose),
            *matches(REFERENCE, prose),
            *matches(ATTRIBUTE, prose),
        ]
        for link in links:
            if ELSEWHERE.match(link) is not None:
                continue
            path, _, anchor = unquote(link).partition("#")
            path = path.partition("?")[0]
            base = "" if path.startswith("/") else posixpath.dirname(file)
            target = (
                file
                if path == ""
                else posixpath.normpath(posixpath.join(base, path.lstrip("/")))
            )
            if target not in files and target not in folders and target != ".":
                broken.append(f"{file}: {link} leads to no file")
            elif (
                anchor != ""
                and target in texts
                and anchor not in anchors(texts[target])
            ):
                broken.append(f"{file}: {link} leads to no heading")
    return broken


def main() -> int:
    commit = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    broken = broken_links(commit)
    print(*broken, sep="\n", end="\n" if len(broken) > 0 else "")
    return 1 if len(broken) > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
