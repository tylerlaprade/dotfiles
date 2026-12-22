#!/opt/homebrew/bin/python3
"""Usage: approve-code [PATH...]
       approve-code --approve REVIEW
       approve-code --check MESSAGE_FILE
       approve-code --check-unsigned MESSAGE_FILE

Records that an Opus or Fable session reviewed code that Sonnet or Haiku wrote, which such code needs before it can be
committed. A worker can start the reviewer itself, as a subagent on Opus.

With paths, it prints their change from HEAD, as commit-own would commit it; without any, the staged change. The last
line gives the command that approves exactly that change. The reviewer reads the change and runs that command only when
the code is right. Any later edit to a file needs a new review of that file.

comment-check.sh, Git's commit-msg hook for every repository, runs --check for a commit whose Co-Authored-By line names
Sonnet or Haiku. It refuses the commit when a file other than prose or media has no approval of its exact change, and
otherwise adds an Agent-Review line naming the model and session that approved it. An approval counts only when the
reviewer's own transcript shows an Opus or Fable model receiving the change and then approving it, so a Sonnet session
cannot approve its own code and an Agent-Review line typed by hand proves nothing. A merge needs a review only for files
that match neither side. The hook runs --check-unsigned for a Claude Code commit that names no Claude model, which is
refused while Sonnet or Haiku is at work in its session.

Approvals are kept in ~/.local/state/agents/code-reviews.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterator

type JSON = dict[str, object]

REVIEWS = Path.home() / ".local/state/agents/code-reviews"
TRANSCRIPTS = Path.home() / ".claude/projects"
SESSIONS = Path.home() / ".claude/sessions"
STRONG = re.compile(r"claude-(?:opus|fable)-")
WEAK = re.compile(r"claude-(?:sonnet|haiku)-")
REVIEW_ID = re.compile(r"[0-9a-f]{64}")
SESSION_LINE = re.compile(r"^Agent-Session-Id: ([0-9A-Za-z-]+)$", re.MULTILINE)
NOT_CODE = frozenset(
    [
        ".md",
        ".markdown",
        ".txt",
        ".rst",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".heic",
        ".icns",
        ".ico",
        ".pdf",
        ".mp3",
        ".wav",
        ".m4a",
        ".ogg",
        ".flac",
        ".mp4",
        ".mov",
        ".webm",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
    ]
)
DIFF = (
    "diff",
    "--cached",
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-renames",
    "--no-relative",
    "--diff-algorithm=myers",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--binary",
    "-U3",
)
TRANSCRIPT_DELAY_SECONDS = 10.0
UNREAD = "unread"
TAIL_BYTES = 65_536


@dataclass(frozen=True)
class Change:
    path: str
    text: str

    @property
    def digest(self) -> str:
        kept = [
            "@@" if line.startswith("@@ ") else line
            for line in self.text.split("\n")
            if not line.startswith("index ")
        ]
        return hashlib.sha256(
            "\n".join([self.path, *kept]).encode("utf-8", "surrogateescape")
        ).hexdigest()

    @property
    def code(self) -> bool:
        return PurePosixPath(self.path).suffix.lower() not in NOT_CODE


def git(*arguments: str, index: Path | None = None) -> str:
    environment = dict(os.environ)
    if index is not None:
        environment["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(
        ["git", *arguments], capture_output=True, check=False, env=environment
    )
    if result.returncode != 0:
        raise SystemExit(
            f"approve-code: git {arguments[0]} failed: {result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout.decode("utf-8", "surrogateescape")


def staged_names(base: str, index: Path | None = None) -> list[str]:
    names = ("diff", "--cached", "--no-renames", "--no-relative", "--name-only", "-z")
    return git(*names, base, index=index).split("\0")[:-1]


def staged_changes(base: str, index: Path | None = None) -> list[Change]:
    text = git(*DIFF, base, index=index)
    parts = re.split(r"^(?=diff --git )", text, flags=re.MULTILINE)
    return [
        Change(path, part)
        for path, part in zip(staged_names(base, index), parts[1:], strict=True)
    ]


def base_tree() -> str:
    head = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return (
        head.stdout.strip()
        if head.returncode == 0
        else git("hash-object", "-t", "tree", os.devnull).strip()
    )


def staged_code() -> list[Change]:
    changes = [change for change in staged_changes(base_tree()) if change.code]
    merging = Path(git("rev-parse", "--git-path", "MERGE_HEAD").strip())
    if not merging.exists():
        return changes
    for parent in merging.read_text().split():
        differing = set(staged_names(parent))
        changes = [change for change in changes if change.path in differing]
    return changes


def code_in(paths: list[str]) -> list[Change]:
    base = base_tree()
    with tempfile.TemporaryDirectory() as folder:
        index = Path(folder) / "index"
        git("read-tree", base, index=index)
        git("add", "-A", "--", *paths, index=index)
        return [change for change in staged_changes(base, index) if change.code]


def show(paths: list[str]) -> int:
    changes = staged_code() if len(paths) == 0 else code_in(paths)
    if len(changes) == 0:
        print("approve-code: no code changes here to review", file=sys.stderr)
        return 1
    digests = [change.digest for change in changes]
    review = hashlib.sha256("\n".join(digests).encode()).hexdigest()
    REVIEWS.mkdir(parents=True, exist_ok=True)
    (REVIEWS / f"{review}.shown").write_text("\n".join(digests) + "\n")
    for change in changes:
        print(change.text.encode("utf-8", "surrogateescape").decode(errors="replace"))
    print(
        "Reading this isn't enough: run it the way it will be used, with long text, line breaks and odd input wherever it takes any."
        " If any of it is wrong, don't approve it: say what to fix. If all of it is right, approve exactly this change:"
    )
    print(f"approve-code --approve {review}")
    return 0


def approve(review: str) -> int:
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if session == "":
        print(
            "approve-code: only a Claude session on Opus or Fable can approve code",
            file=sys.stderr,
        )
        return 1
    shown = REVIEWS / f"{review}.shown"
    if REVIEW_ID.fullmatch(review) is None or not shown.exists():
        print(
            "approve-code: no such review; run approve-code PATH... to see the change first",
            file=sys.stderr,
        )
        return 1
    digests = shown.read_text().split()
    for digest in digests:
        with (REVIEWS / digest).open("a") as record:
            record.write(json.dumps({"review": review, "session": session}) + "\n")
    files = "1 file" if len(digests) == 1 else f"{len(digests)} files"
    print(f"Approved the change to {files}. It can be committed as it is.")
    return 0


def entries(transcript: Path, needle: str) -> Iterator[JSON]:
    with transcript.open(errors="replace") as lines:
        for line in lines:
            if needle not in line:
                continue
            try:
                entry: object = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield cast("JSON", entry)


def message_of(entry: JSON) -> JSON:
    message = entry.get("message")
    return cast("JSON", message) if isinstance(message, dict) else {}


def blocks(entry: JSON) -> list[JSON]:
    content = message_of(entry).get("content")
    listed = cast("list[object]", content) if isinstance(content, list) else []
    return [cast("JSON", block) for block in listed if isinstance(block, dict)]


def transcripts(session: str) -> list[Path]:
    return [
        *TRANSCRIPTS.glob(f"*/{session}.jsonl"),
        *TRANSCRIPTS.glob(f"*/{session}/subagents/**/*.jsonl"),
    ]


def reads_a_change(transcript: Path, result: str) -> bool:
    return any(
        block.get("type") == "tool_use"
        and block.get("id") == result
        and block.get("name") in {"Bash", "Read"}
        for entry in entries(transcript, result)
        for block in blocks(entry)
    )


def approving_model(transcript: Path, review: str) -> str | None:
    received: list[str] = []
    called = None
    for entry in entries(transcript, review):
        model = message_of(entry).get("model")
        for block in blocks(entry):
            if block.get("type") == "tool_result":
                received.append(str(block.get("tool_use_id")))
            call = block.get("input")
            if (
                block.get("type") == "tool_use"
                and isinstance(model, str)
                and isinstance(call, dict)
                and f"approve-code --approve {review}"
                in str(cast("JSON", call).get("command"))
            ):
                if any(reads_a_change(transcript, result) for result in received):
                    return model
                called = UNREAD
    return called


def approvals(digest: str) -> list[tuple[str, str]]:
    record = REVIEWS / digest
    if not record.exists():
        return []
    found = [
        cast("dict[str, str]", json.loads(line))
        for line in record.read_text().splitlines()
    ]
    return [(entry["review"], entry["session"]) for entry in found]


def reviewers(digest: str) -> list[tuple[str, str]]:
    return [
        (model, session)
        for review, session in approvals(digest)
        for transcript in transcripts(session)
        if (model := approving_model(transcript, review)) is not None
    ]


def verified(changes: list[Change]) -> tuple[list[Change], set[tuple[str, str]]]:
    deadline = time.monotonic() + TRANSCRIPT_DELAY_SECONDS
    refused: list[Change] = []
    found: set[tuple[str, str]] = set()
    for change in changes:
        while True:
            known = reviewers(change.digest)
            strong = [one for one in known if STRONG.match(one[0]) is not None]
            if (
                len(strong) > 0
                or len(known) >= len(approvals(change.digest))
                or time.monotonic() > deadline
            ):
                break
            time.sleep(0.25)
        if len(strong) == 0:
            refused.append(change)
        else:
            found.add(strong[0])
    return refused, found


def check(message_file: str) -> int:
    changes = staged_code()
    if len(changes) == 0:
        return 0
    refused, found = verified(changes)
    if len(refused) > 0:
        paths = " ".join(change.path for change in refused)
        print(
            "approve-code: Sonnet or Haiku wrote this code, so have an Opus or Fable session or subagent run"
            f" `approve-code` on these files, read the change and approve it, then commit again: {paths}",
            file=sys.stderr,
        )
        return 1
    git(
        "interpret-trailers",
        "--in-place",
        "--if-exists=addIfDifferent",
        *(f"--trailer=Agent-Review: {model} {session}" for model, session in found),
        message_file,
    )
    return 0


def last_answer(transcript: Path) -> JSON:
    with transcript.open("rb") as file:
        size = file.seek(0, os.SEEK_END)
        for start in (max(0, size - TAIL_BYTES), 0):
            file.seek(start)
            for line in reversed(file.read().split(b"\n")):
                if b'"claude-' not in line:
                    continue
                try:
                    entry: object = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    message = message_of(cast("JSON", entry))
                    if str(message.get("model")).startswith("claude-"):
                        return message
    return {}


def process_start(session: str) -> float:
    starts = [0.0]
    for file in SESSIONS.glob("*.json"):
        record = cast("JSON", json.loads(file.read_text()))
        started = record.get("startedAt")
        if record.get("sessionId") == session and isinstance(started, int):
            starts.append(started / 1000)
    return max(starts)


def weak_model_at_work(transcript: Path) -> bool:
    answer = last_answer(transcript)
    finished = "subagents" in transcript.parts and answer.get("stop_reason") in {
        "end_turn",
        "stop_sequence",
    }
    return not finished and WEAK.match(str(answer.get("model"))) is not None


def check_unsigned(message_file: str) -> int:
    session = SESSION_LINE.search(Path(message_file).read_text(errors="replace"))
    if session is None:
        return 0
    started = process_start(session[1])
    if (
        not any(
            transcript.stat().st_mtime >= started and weak_model_at_work(transcript)
            for transcript in transcripts(session[1])
        )
        or len(staged_code()) == 0
    ):
        return 0
    print(
        "approve-code: this commit names no model and Sonnet or Haiku is at work in this session, so add the"
        " Co-Authored-By line of the Claude model that wrote the change, then commit again",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    match sys.argv[1:]:
        case ["--approve", review]:
            return approve(review)
        case ["--check", message_file]:
            return check(message_file)
        case ["--check-unsigned", message_file]:
            return check_unsigned(message_file)
        case [first, *_] if first.startswith("-"):
            print(__doc__, file=sys.stderr)
            return 2
        case paths:
            return show(paths)


if __name__ == "__main__":
    sys.exit(main())
