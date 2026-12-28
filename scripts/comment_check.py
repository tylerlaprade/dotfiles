#!/opt/homebrew/bin/python3
"""Usage: comment_check

Refuses a commit whose staged diff adds comments. comment-check.sh, Git's commit-msg hook for every repository
(hook.comment-check in .gitconfig), runs it for agent commits only, the ones carrying an Agent-Session or Agent-Harness
trailer, and a commit Tyler makes by hand is never checked. A comment's reason goes in the commit message, and a choice
someone might undo gets a test.

It finds comments with a small lexer per language, so a `//` in a URL or a `#` in a string is no comment. A comment
line is allowed when it sits before the file's first code, is a machine-read directive such as a shebang, or is a
line the commit also removes, which covers a move or a rename. In a merge, only a line that no parent has counts as
added. Suppression directives pass with a warning. Markdown, plain text, lockfiles, vendored paths and generated files
are left alone.
"""

from __future__ import annotations

import bisect
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

REFUSAL = "comment-check: comments are out. Put the reason in the commit message, and a choice someone might undo gets a test."
HEADER_LINES = 5
MAX_ESCAPED_CHAR_LENGTH = 12


@dataclass(frozen=True)
class Quote:
    opener: str
    closer: str
    escapes: bool = True
    multiline: bool = False


@dataclass(frozen=True)
class Block:
    opener: str
    closer: str
    nested: bool = False


@dataclass(frozen=True)
class Syntax:
    line_markers: tuple[str, ...] = ()
    blocks: tuple[Block, ...] = ()
    quotes: tuple[Quote, ...] = ()
    boundary: str | None = None
    char_literals: bool = False
    regex_literals: bool = False
    escapes_outside: tuple[str, ...] = ()
    heredocs: bool = False
    yaml_scalars: bool = False


@dataclass(frozen=True)
class Comment:
    line: int
    text: str
    header: bool


C_BLOCK = Block("/*", "*/")
NESTED_C_BLOCK = Block("/*", "*/", nested=True)
DOUBLE = Quote('"', '"')
SINGLE = Quote("'", "'")
VERBATIM_SINGLE = Quote("'", "'", escapes=False, multiline=True)
MULTILINE_DOUBLE = Quote('"', '"', multiline=True)
SHELL_BOUNDARY = " \t\n;&|("
WORD_BOUNDARY = " \t\n"

RUST = Syntax(
    line_markers=("//",),
    blocks=(NESTED_C_BLOCK,),
    quotes=(
        Quote('r##"', '"##', escapes=False, multiline=True),
        Quote('r#"', '"#', escapes=False, multiline=True),
        Quote('r"', '"', escapes=False, multiline=True),
        MULTILINE_DOUBLE,
    ),
    char_literals=True,
)
JAVASCRIPT = Syntax(
    line_markers=("//",),
    blocks=(C_BLOCK,),
    quotes=(DOUBLE, SINGLE, Quote("`", "`", multiline=True)),
    regex_literals=True,
)
SWIFT = Syntax(
    line_markers=("//",),
    blocks=(NESTED_C_BLOCK,),
    quotes=(
        Quote('"""', '"""', multiline=True),
        Quote('#"', '"#', escapes=False),
        DOUBLE,
    ),
)
GO = Syntax(
    line_markers=("//",),
    blocks=(C_BLOCK,),
    quotes=(DOUBLE, Quote("`", "`", escapes=False, multiline=True)),
    char_literals=True,
)
C_FAMILY = Syntax(
    line_markers=("//",),
    blocks=(C_BLOCK,),
    quotes=(DOUBLE,),
    char_literals=True,
)
CSS = Syntax(blocks=(C_BLOCK,), quotes=(DOUBLE, SINGLE))
HTML = Syntax(blocks=(Block("<!--", "-->"),))
SHELL = Syntax(
    line_markers=("#",),
    quotes=(VERBATIM_SINGLE, Quote('"', '"', multiline=True)),
    boundary=SHELL_BOUNDARY,
    escapes_outside=("\\",),
    heredocs=True,
)
PYTHON = Syntax(
    line_markers=("#",),
    quotes=(
        Quote('"""', '"""', multiline=True),
        Quote("'''", "'''", multiline=True),
        DOUBLE,
        SINGLE,
    ),
)
RUBY = Syntax(
    line_markers=("#",),
    quotes=(Quote("'", "'", multiline=True), MULTILINE_DOUBLE),
    heredocs=True,
)
TOML = Syntax(
    line_markers=("#",),
    quotes=(
        Quote('"""', '"""', multiline=True),
        Quote("'''", "'''", escapes=False, multiline=True),
        DOUBLE,
        Quote("'", "'", escapes=False),
    ),
)
YAML = Syntax(
    line_markers=("#",),
    quotes=(DOUBLE, Quote("'", "'", escapes=False)),
    boundary=WORD_BOUNDARY,
    yaml_scalars=True,
)
NIX = Syntax(
    line_markers=("#",),
    blocks=(C_BLOCK,),
    quotes=(Quote("''", "''", escapes=False, multiline=True), MULTILINE_DOUBLE),
)
LUA = Syntax(
    line_markers=("--",),
    blocks=(
        Block("--[==[", "]==]"),
        Block("--[=[", "]=]"),
        Block("--[[", "]]"),
    ),
    quotes=(
        Quote("[==[", "]==]", escapes=False, multiline=True),
        Quote("[=[", "]=]", escapes=False, multiline=True),
        Quote("[[", "]]", escapes=False, multiline=True),
        DOUBLE,
        SINGLE,
    ),
)
SQL = Syntax(
    line_markers=("--",),
    blocks=(C_BLOCK,),
    quotes=(Quote("'", "'", escapes=False, multiline=True), MULTILINE_DOUBLE),
)
LISP = Syntax(
    line_markers=(";",),
    blocks=(Block("#|", "|#", nested=True),),
    quotes=(MULTILINE_DOUBLE,),
    escapes_outside=("#\\",),
)
INI = Syntax(line_markers=(";",), boundary=WORD_BOUNDARY)
JQ = Syntax(line_markers=("#",), quotes=(DOUBLE,))

BY_SUFFIX = {
    ".rs": RUST,
    ".js": JAVASCRIPT,
    ".mjs": JAVASCRIPT,
    ".cjs": JAVASCRIPT,
    ".jsx": JAVASCRIPT,
    ".ts": JAVASCRIPT,
    ".mts": JAVASCRIPT,
    ".cts": JAVASCRIPT,
    ".tsx": JAVASCRIPT,
    ".swift": SWIFT,
    ".go": GO,
    ".c": C_FAMILY,
    ".h": C_FAMILY,
    ".cc": C_FAMILY,
    ".cpp": C_FAMILY,
    ".hpp": C_FAMILY,
    ".m": C_FAMILY,
    ".mm": C_FAMILY,
    ".java": C_FAMILY,
    ".kt": C_FAMILY,
    ".css": CSS,
    ".html": HTML,
    ".htm": HTML,
    ".xml": HTML,
    ".svg": HTML,
    ".plist": HTML,
    ".sh": SHELL,
    ".bash": SHELL,
    ".zsh": SHELL,
    ".py": PYTHON,
    ".rb": RUBY,
    ".toml": TOML,
    ".yml": YAML,
    ".yaml": YAML,
    ".nix": NIX,
    ".lua": LUA,
    ".sql": SQL,
    ".el": LISP,
    ".lisp": LISP,
    ".scm": LISP,
    ".clj": LISP,
    ".ini": INI,
    ".cfg": INI,
    ".jq": JQ,
}
BY_NAME = {
    ".zshrc": SHELL,
    ".zshenv": SHELL,
    ".zprofile": SHELL,
    ".bashrc": SHELL,
    ".bash_profile": SHELL,
    ".profile": SHELL,
}
BY_INTERPRETER = {
    "sh": SHELL,
    "bash": SHELL,
    "zsh": SHELL,
    "python": PYTHON,
    "python3": PYTHON,
    "ruby": RUBY,
    "node": JAVASCRIPT,
    "bun": JAVASCRIPT,
    "deno": JAVASCRIPT,
    "lua": LUA,
}
EMBEDDED = {"script": JAVASCRIPT, "style": CSS}
EMBEDDED_BLOCK = re.compile(
    r"<(script|style)\b[^>]*>(.*?)</\1\s*>", re.DOTALL | re.IGNORECASE
)
HEREDOC = re.compile(r"(?<!<)<<(?!<)[-~]?\s*(['\"]?)([A-Za-z_]\w*)\1")
BLOCK_SCALAR = re.compile(r"[:-]\s+[|>][+-]?[0-9]?[+-]?\s*(?:#.*)?$")
REGEX_PRECEDERS = frozenset("(,=:[!&|?{};+-*%<>~^")
GENERATED = re.compile(
    r"@generated|code generated|auto-?generated|do not edit", re.IGNORECASE
)
VENDORED_FOLDERS = frozenset({"node_modules", "vendor", "third_party", "Pods"})
SUPPRESSION = re.compile(
    r"shellcheck\s+disable=|swiftlint:\s*disable|noqa\b|type:\s*ignore|@ts-|eslint-disable|biome-ignore|pyright:|pyrefly:|ruff:|pylint:",
    re.IGNORECASE,
)
DIRECTIVE = re.compile(r"shellcheck\s|swiftlint:|type:|vim?:|coding[:=]")
GO_DIRECTIVE = re.compile(r"//(?:go:[a-z]|(?:export|extern|line)\s)")
DRIZZLE_BREAKPOINT = "--> statement-breakpoint"
HUNK = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)")
COMMENT_WORD = re.compile(r"\w+(?:['-]\w+)*")


class Scanner:
    def __init__(self, text: str, syntax: Syntax) -> None:
        self.text = text
        self.syntax = syntax
        self.newlines = [at for at, char in enumerate(text) if char == "\n"]
        self.comments: list[Comment] = []
        self.seen_code = False
        self.previous = ""

    def run(self) -> list[Comment]:
        index = 0
        while index < len(self.text):
            index = self.step(index)
        return self.comments

    def step(self, index: int) -> int:
        char = self.text[index]
        if char.isspace():
            return index + 1
        for consume in (
            self.block,
            self.line_comment,
            self.quoted,
            self.char_literal,
            self.regex,
            self.escaped,
        ):
            if (end := consume(index)) is not None:
                return end
        self.mark_code(char)
        return index + 1

    def mark_code(self, char: str) -> None:
        self.seen_code = True
        self.previous = char

    def record(self, start: int, end: int) -> None:
        header = not self.seen_code
        first_line = bisect.bisect_left(self.newlines, start) + 1
        for offset, part in enumerate(self.text[start:end].split("\n")):
            self.comments.append(
                Comment(first_line + offset, part.rstrip("\r"), header)
            )

    def block(self, index: int) -> int | None:
        for rule in self.syntax.blocks:
            if self.text.startswith(rule.opener, index):
                end = self.block_end(index, rule)
                self.record(index, end)
                return end
        return None

    def block_end(self, index: int, rule: Block) -> int:
        depth = 1
        cursor = index + len(rule.opener)
        while depth > 0:
            close = self.text.find(rule.closer, cursor)
            if close == -1:
                return len(self.text)
            nested = self.text.find(rule.opener, cursor, close) if rule.nested else -1
            if nested == -1:
                depth -= 1
                cursor = close + len(rule.closer)
            else:
                depth += 1
                cursor = nested + len(rule.opener)
        return cursor

    def at_boundary(self, index: int) -> bool:
        boundary = self.syntax.boundary
        return boundary is None or index == 0 or self.text[index - 1] in boundary

    def line_comment(self, index: int) -> int | None:
        for marker in self.syntax.line_markers:
            if self.text.startswith(marker, index) and self.at_boundary(index):
                end = self.text.find("\n", index)
                end = len(self.text) if end == -1 else end
                if (
                    self.syntax is SQL
                    and self.text[index:end].removesuffix("\r") == DRIZZLE_BREAKPOINT
                ):
                    return end
                self.record(index, end)
                return end
        return None

    def quoted(self, index: int) -> int | None:
        for quote in self.syntax.quotes:
            if self.text.startswith(quote.opener, index):
                self.mark_code(quote.closer[-1])
                return self.quote_end(index + len(quote.opener), quote)
        return None

    def quote_end(self, start: int, quote: Quote) -> int:
        cursor = start
        while cursor < len(self.text):
            char = self.text[cursor]
            if quote.escapes and char == "\\":
                cursor += 2
            elif self.text.startswith(quote.closer, cursor):
                return cursor + len(quote.closer)
            elif char == "\n" and not quote.multiline:
                return cursor
            else:
                cursor += 1
        return len(self.text)

    def char_literal(self, index: int) -> int | None:
        if not self.syntax.char_literals or self.text[index] != "'":
            return None
        self.mark_code("'")
        if self.text.startswith("\\", index + 1):
            close = self.text.find("'", index + 3)
            return (
                index + 1
                if close == -1 or close - index > MAX_ESCAPED_CHAR_LENGTH
                else close + 1
            )
        if self.text.startswith("'", index + 2):
            return index + 3
        return index + 1

    def regex(self, index: int) -> int | None:
        if (
            not self.syntax.regex_literals
            or self.text[index] != "/"
            or self.previous not in REGEX_PRECEDERS
        ):
            return None
        cursor = index + 1
        in_class = False
        while cursor < len(self.text) and self.text[cursor] != "\n":
            char = self.text[cursor]
            if char == "\\":
                cursor += 1
            elif char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif char == "/" and not in_class:
                self.mark_code("/")
                return cursor + 1
            cursor += 1
        return None

    def escaped(self, index: int) -> int | None:
        for prefix in self.syntax.escapes_outside:
            if self.text.startswith(prefix, index):
                self.mark_code(prefix[-1])
                return min(index + len(prefix) + 1, len(self.text))
        return None


def blank_heredoc_bodies(text: str) -> str:
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        match = (
            None
            if lines[index].lstrip().startswith("#")
            else HEREDOC.search(lines[index])
        )
        end = (
            None
            if match is None
            else next(
                (
                    at
                    for at in range(index + 1, len(lines))
                    if lines[at].strip() == match.group(2)
                ),
                None,
            )
        )
        if end is None:
            index += 1
        else:
            lines[index + 1 : end] = [""] * (end - index - 1)
            index = end + 1
    return "\n".join(lines)


def blank_block_scalars(text: str) -> str:
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        index += 1
        if BLOCK_SCALAR.search(lines[index - 1]) is None:
            continue
        key_text = lines[index - 1].lstrip(" -")
        floor = len(lines[index - 1]) - len(
            lines[index - 1].lstrip(" ") if key_text[:1] in "|>" else key_text
        )
        while index < len(lines) and (
            lines[index].strip() == "" or indentation(lines[index]) > floor
        ):
            lines[index] = ""
            index += 1
    return "\n".join(lines)


def indentation(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def comments_in(text: str, syntax: Syntax) -> list[Comment]:
    prepared = text
    if syntax.heredocs:
        prepared = blank_heredoc_bodies(prepared)
    if syntax.yaml_scalars:
        prepared = blank_block_scalars(prepared)
    found = Scanner(prepared, syntax).run()
    if syntax is HTML:
        found += embedded_comments(text)
    return found


def embedded_comments(text: str) -> list[Comment]:
    found: list[Comment] = []
    for match in EMBEDDED_BLOCK.finditer(text):
        first_line = text.count("\n", 0, match.start(2))
        found.extend(
            Comment(comment.line + first_line, comment.text, header=False)
            for comment in Scanner(
                match.group(2), EMBEDDED[match.group(1).lower()]
            ).run()
        )
    return found


def syntax_of(path: str, text: str) -> Syntax | None:
    name = PurePosixPath(path).name
    suffix = PurePosixPath(path).suffix
    if suffix in BY_SUFFIX:
        return BY_SUFFIX[suffix]
    if name in BY_NAME:
        return BY_NAME[name]
    if suffix == "" and text.startswith("#!"):
        words = text.split("\n", 1)[0][2:].split()
        if words != [] and PurePosixPath(words[0]).name == "env":
            words = [word for word in words[1:] if not word.startswith("-")]
        return BY_INTERPRETER.get(PurePosixPath(words[0]).name) if words != [] else None
    return None


def is_vendored_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    return (
        any(part in VENDORED_FOLDERS for part in pure.parts[:-1])
        or name.endswith(".lock")
        or "-lock." in name
        or ".lock." in name
        or ".min." in name
    )


def is_generated(text: str) -> bool:
    return GENERATED.search("\n".join(text.split("\n")[:HEADER_LINES])) is not None


def git(*arguments: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *arguments],
        input=stdin,
        capture_output=True,
        check=True,
    ).stdout


@dataclass
class Hunk:
    path: str
    old_path: str | None
    removed: list[int]
    added: list[int]


@dataclass
class StagedChange:
    added: dict[str, list[int]]
    removed: set[str]
    hunks: list[Hunk]


def merged_parents() -> list[str]:
    heads = Path(git("rev-parse", "--git-path", "MERGE_HEAD").decode().strip())
    return heads.read_text().split() if heads.exists() else []


def staged_change() -> StagedChange:
    change = change_since()
    for parent in merged_parents():
        other = change_since(parent)
        change.removed |= other.removed
        change.added = {
            path: kept
            for path, lines in change.added.items()
            if (kept := sorted(set(lines) & set(other.added.get(path, [])))) != []
        }
    return change


def change_since(*revision: str) -> StagedChange:
    diff = git(
        "diff",
        "--cached",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "-M",
        "-U0",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        *revision,
    ).decode(errors="replace")
    change = StagedChange({}, set(), [])
    path: str | None = None
    old_path: str | None = None
    in_hunk = False
    new_line = 0
    old_line = 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif in_hunk and line.startswith("+"):
            if path is not None:
                change.added.setdefault(path, []).append(new_line)
                change.hunks[-1].added.append(new_line)
            new_line += 1
        elif in_hunk and line.startswith("-"):
            change.removed.add(line[1:].strip())
            change.hunks[-1].removed.append(old_line)
            old_line += 1
        elif not in_hunk and line.startswith("--- "):
            old_path = None if line == "--- /dev/null" else line[6:].split("\t")[0]
        elif not in_hunk and line.startswith("+++ "):
            path = None if line == "+++ /dev/null" else line[6:].split("\t")[0]
        elif (hunk := HUNK.match(line)) is not None:
            in_hunk = True
            old_line = int(hunk.group(1))
            new_line = int(hunk.group(2))
            if path is not None:
                change.hunks.append(Hunk(path, old_path, [], []))
            else:
                change.hunks.append(Hunk("", old_path, [], []))
    return change


def staged_texts(paths: list[str], revision: str = "") -> dict[str, str]:
    if paths == []:
        return {}
    raw = git(
        "cat-file",
        "--batch",
        stdin="".join(f"{revision}:{path}\n" for path in paths).encode(),
    )
    texts: dict[str, str] = {}
    cursor = 0
    for path in paths:
        end = raw.index(b"\n", cursor)
        header = raw[cursor:end].split()
        if header[-1] in {b"missing", b"ambiguous", b"submodule"}:
            cursor = end + 1
            continue
        size = int(header[2])
        if header[1] == b"blob":
            texts[path] = raw[end + 1 : end + 1 + size].decode(errors="replace")
        cursor = end + size + 2
    return texts


def attribute_excluded(paths: list[str]) -> set[str]:
    if paths == [] or not Path(".gitattributes").exists():
        return set()
    raw = git(
        "check-attr", "-z", "linguist-generated", "linguist-vendored", "--", *paths
    ).split(b"\0")
    return {
        raw[at].decode()
        for at in range(0, len(raw) - 2, 3)
        if raw[at + 2] in {b"set", b"true"}
    }


def directive_kind(comment: Comment, path: str) -> str | None:
    if comment.line == 1 and comment.text.startswith("#!"):
        return "allowed"
    if path.endswith(".go") and GO_DIRECTIVE.match(comment.text) is not None:
        return "allowed"
    body = comment.text.lstrip("#/;-*<!> \t")
    if SUPPRESSION.match(body) is not None:
        return "suppression"
    if DIRECTIVE.match(body) is not None:
        return "allowed"
    return None


@dataclass
class Findings:
    refused: list[str]
    warned: list[str]


def comment_words(text: str) -> list[str]:
    return COMMENT_WORD.findall(text.casefold())


def consume_words(pool: list[str], words: list[str]) -> bool:
    taken: list[int] = []
    cursor = 0
    for word in words:
        try:
            cursor = pool.index(word, cursor) + 1
        except ValueError:
            return False
        taken.append(cursor - 1)
    for at in reversed(taken):
        del pool[at]
    return True


def runs_of(lines: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for line in sorted(lines):
        if runs != [] and runs[-1][-1] == line - 1:
            runs[-1].append(line)
        else:
            runs.append([line])
    return runs


def removed_comment_words(hunks: list[Hunk]) -> list[list[str]]:
    old_paths = sorted({hunk.old_path for hunk in hunks if hunk.old_path is not None})
    old_texts = staged_texts(old_paths, "HEAD")
    pools: list[list[str]] = []
    for hunk in hunks:
        text = None if hunk.old_path is None else old_texts.get(hunk.old_path)
        syntax = (
            None
            if text is None or hunk.old_path is None
            else syntax_of(hunk.old_path, text)
        )
        removed = set(hunk.removed)
        pools.append(
            []
            if text is None or syntax is None
            else [
                word
                for comment in comments_in(text, syntax)
                if comment.line in removed
                for word in comment_words(comment.text)
            ]
        )
    return pools


def trimmed_lines(
    change: StagedChange, flagged: dict[str, dict[int, str]]
) -> set[tuple[str, int]]:
    hunks = [
        hunk
        for hunk in change.hunks
        if hunk.removed != []
        and any(line in flagged.get(hunk.path, {}) for line in hunk.added)
    ]
    passed: set[tuple[str, int]] = set()
    for hunk, pool in zip(hunks, removed_comment_words(hunks), strict=True):
        texts = flagged[hunk.path]
        for run in runs_of([line for line in hunk.added if line in texts]):
            words = [word for line in run for word in comment_words(texts[line])]
            if pool != [] and consume_words(pool, words):
                passed.update((hunk.path, line) for line in run)
    return passed


def check(change: StagedChange) -> Findings:
    findings = Findings([], [])
    wanted = [path for path in change.added if path_is_candidate(path)]
    texts = staged_texts(wanted)
    skipped = attribute_excluded(list(texts))
    reports: dict[tuple[str, int], str] = {}
    flagged: dict[str, dict[int, str]] = {}
    for path, text in texts.items():
        syntax = syntax_of(path, text)
        if syntax is None or path in skipped or is_generated(text):
            continue
        lines = text.split("\n")
        added = set(change.added[path])
        for comment in comments_in(text, syntax):
            if comment.line not in added or comment.header:
                continue
            source = lines[comment.line - 1].strip()
            report = f"  {path}:{comment.line}: {source}"
            kind = directive_kind(comment, path)
            if kind == "suppression":
                findings.warned.append(report)
            elif kind is None and source not in change.removed:
                reports[(path, comment.line)] = report
                flagged.setdefault(path, {})[comment.line] = comment.text
    passed = trimmed_lines(change, flagged)
    findings.refused = [report for key, report in reports.items() if key not in passed]
    return findings


def path_is_candidate(path: str) -> bool:
    suffix = PurePosixPath(path).suffix
    return not is_vendored_path(path) and (
        suffix in BY_SUFFIX or PurePosixPath(path).name in BY_NAME or suffix == ""
    )


def main() -> int:
    if len(sys.argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    findings = check(staged_change())
    if findings.warned != []:
        print("comment-check: warning, these suppress a check:", file=sys.stderr)
        print("\n".join(findings.warned), file=sys.stderr)
    if findings.refused != []:
        print(REFUSAL, file=sys.stderr)
        print("\n".join(findings.refused), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
