#!/opt/homebrew/bin/python3
"""Usage: push-tests REMOTE URL < git's pre-push ref lines
       push-tests --run REPOSITORY FOLDER TEST[=CONTENT]...
       push-tests --turn PLACE REPOSITORY FOLDER TEST=CONTENT...
       push-tests --check FOLDER
       push-tests --covering REPOSITORY COMMIT < changed paths

Git's pre-push hook for ~/Code/dotfiles, agents, session-guard, claude-title and cw (hook.push-tests in
.config/git/NAME.gitconfig). Before a push goes out,
it runs the tests that cover the files the push changes and refuses the push when one fails, so a break shows here
instead of as a red CI run. Whatever a push changes, it first runs the commit's quick checks, dotfiles'
scripts/ci/quick-checks.sh or agents' lint, on a copy of the commit laid out as in ~/Code, where the shared lint policy
the configs extend resolves.

A test covers a changed file when the test, or a helper in tests/lib that it or another of its helpers names, as the
pushed commit has them, names the file. Code (an executable, a file
with a code suffix or a shell startup file) is named by its path or by a short name no other tracked file answers to:
its basename, for a command in scripts/bin or a Python module also its basename without the extension, and the name
of each link to it, such as scripts/bin/commit-own, or by a glob joined to the test's repository root, as in
REPOSITORY.glob("scripts/sync/*.py") or REPOSITORY / "scripts/**/*.sh", for a test that copies a folder whole or derives
what it checks from another file. A data file is named only where a test reads it from the
repository itself, its path joined to the test's repository root (REPOSITORY or parents[1] in Python, repo_root or
${0:A:h:h} in zsh): the fake repos and homes the tests build mirror the real layout, so a data path or basename
written anywhere else, such as scripts/setup/login-items.json or default-apps.json, names a fixture. A changed test
covers itself. When nothing maps, nothing runs, as for a daily sync's push of settings data. In agents, every library
and tool reaches the others through imports and path loads that a name search cannot follow exactly, so a push that
changes any code besides tests runs every test, and a push of tests, data or prose runs only what covers it. The one
exception is test_review_tabs.py, which opens review tabs against a fake terminal and takes far longer than the rest: it
runs only when it covers a change, by the names it holds, as a test in dotfiles does. A push
whose remote branch has commits the push lacks is refused before any test runs, from the remote commit git hands the
hook.

The tests run in the pushed commit's snapshot, which repo-snapshot.sh extracts as each commit lands, under a shared
lock on its .in-use file so that a newer commit's snapshot never prunes it mid-run. So they test exactly what is
pushed, and other sessions' uncommitted edits play no part. When that snapshot is missing, they run in the working
tree, and a failure there names the working tree's uncommitted files. With --run, it runs the tests it is given, of
REPOSITORY, in FOLDER, three at a time, and prints the path of each one that failed; the hook runs that inside one heavy
job, so the tests wait their turn instead of crowding the Mac, and scripts/ci/run-tests.sh runs it on GitHub. With
--covering, it prints the tests that cover the paths it reads, which scripts/ci/mac-work.py asks for a push made without
this hook.

In session-guard, claude-title and cw, a push that changes more than Markdown runs the repository's own check script
instead, inside heavy, in the working tree, where Cargo's build is warm, and every push there checks the links in its
Markdown files first. In every repository, a push that changes a workflow GitHub could not parse is refused. A pass counts for later pushes of the same
content when nothing was uncommitted. With --check, which the hook runs inside heavy, it runs FOLDER's check script.

Every check runs as `heavy --pre-push`, so memory-watch pauses it only when memory is strained. A test that fails after
such a pause runs once more, and so does a check script, and the push reports it. Only a pause of this very job, as
memory-watch recorded it, while that test ran counts; any other failure stands.

A test that passed in a snapshot never runs again on the same content: the test itself and every file that would select
it, each by path, mode and blob. ~/.local/state/push-tests/REPOSITORY keeps one file per test and content, which the run
holds locked until it has written how it ended. A push that finds one locked runs its other tests, then takes that run's
result, pass or failure. A failure counts only for the pushes that waited on it, a run that died leaves no result, and a
run in the working tree is never kept, except a cargo project's ./check of a tree that is exactly the commit.

A push that waits keeps a file in ~/.local/state/push-tests/line/REPOSITORY, its place, locked while it lives and
naming its commit, where it goes, its tests and its git process. When heavy starts a push's job, which is --turn, the
job runs the tests of the newest push in line that contains its commit and goes to the same branch, in that one's
snapshot, so a steady stream of pushes can't keep putting the tests off. When they pass, the older push waits for the
newer one's git to end, and is done once the remote-tracking branch holds its commit. A pass alone isn't enough, since
the newer commit may hold the fix for a fault in the older one. When the newer push fails, goes away or never lands,
the older one runs its own tests. Each push that passes tells the ones it contains, which leave heavy's line when it
lands. A push of several branches at once takes no part in this.

A test that failed and then passed on the same content is flaky. Its failure's output moves to
~/.local/state/push-tests/flakes/REPOSITORY/TEST/CONTENT, dated when it failed, where the stuck scan finds it.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, assert_never, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import TextIO

type JSON = dict[str, object]

parse_json: Callable[[bytes], object] = json.loads

HEAVY = Path(__file__).resolve().parent / "bin" / "heavy"
LAUNCHD = 1
PYTHON = "/opt/homebrew/bin/python3"
COMMANDS = PurePosixPath("scripts/bin")
ROOT = PurePosixPath(".")
CODE_SUFFIXES = {
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".mts",
    ".cts",
    ".py",
    ".sh",
    ".zsh",
    ".swift",
    ".lua",
    ".ts",
    ".tsx",
    ".jq",
}
SHELL_STARTUP = {".zshrc", ".zshenv", ".zprofile"}
FROM_THE_REPOSITORY = (
    r"""(?:REPOSITORY\s*/\s*["']|parents\[1\]\s*/\s*["']|repo_root\}?/|\{0:A:h:h\}/)"""
)
REPOSITORY_GLOB = re.compile(
    rf"""(?:{FROM_THE_REPOSITORY}|(?:REPOSITORY|parents\[1\])\.glob\(["'])([^"'\s]*\*[^"'\s]*)"""
)
NO_COMMIT = "0" * 40
EXECUTABLE_MODE = "100755"
LINK_MODE = "120000"
PASSED = "passed\n"
FAILED = "failed\n"
RESULTS_KEPT_PER_TEST = 50
RESULTS = Path.home() / ".local" / "state" / "push-tests"
FLAKES = RESULTS / "flakes"
LINE = RESULTS / "line"
EVENTS_PER_WAKE = 8
TESTS_AT_ONCE = 3
JOB_STARTED = "HEAVY_STARTED"
MEMORY_EPISODE = Path.home() / ".local" / "state" / "agents" / "memory-episode.json"


@dataclass(frozen=True)
class Suite:
    folder: PurePosixPath
    pattern: str
    discovered: bool = False

    def holds(self, path: PurePosixPath) -> bool:
        return path.parent == self.folder / "tests" and path.match(self.pattern)

    def helps(self, path: PurePosixPath) -> bool:
        return path.parent == self.folder / "tests/lib"

    def command(self, test: PurePosixPath) -> list[str]:
        if self.discovered:
            return [
                PYTHON,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                test.name,
            ]
        if test.suffix == ".zsh":
            return ["zsh", str(test)]
        return [PYTHON, "-m", "unittest", str(test)]

    def environment(self) -> dict[str, str]:
        return {**outside_git(), "PYTHONDONTWRITEBYTECODE": "1"}


@dataclass(frozen=True)
class Repository:
    name: str
    suites: tuple[Suite, ...]
    every_test_on_code: bool
    quick_checks: str
    only_when_named: tuple[str, ...] = ()

    @property
    def snapshots(self) -> Path:
        return Path.home() / ".local" / "share" / self.name

    @property
    def results(self) -> Path:
        return RESULTS / self.name

    def waits_to_be_named(self, test: PurePosixPath) -> bool:
        return any(test.match(pattern) for pattern in self.only_when_named)


DOTFILES = Repository(
    "dotfiles",
    (
        Suite(ROOT, "*.py"),
        Suite(ROOT, "*.zsh"),
    ),
    every_test_on_code=False,
    quick_checks="scripts/ci/quick-checks.sh",
)
AGENTS = Repository(
    "agents",
    (Suite(ROOT, "test_*.py", discovered=True),),
    every_test_on_code=True,
    quick_checks="lint",
    only_when_named=("test_review_tabs.py",),
)
REPOSITORIES = {repository.name: repository for repository in (DOTFILES, AGENTS)}
CARGO_PROJECTS = {"claude-title", "cw", "session-guard"}
CARGO_CHECK = "check"
WORKFLOWS = PurePosixPath(".github/workflows")


@dataclass(frozen=True)
class TrackedFile:
    path: PurePosixPath
    mode: str
    blob: str


@dataclass(frozen=True)
class TestSource:
    path: PurePosixPath
    text: str
    globs: tuple[str, ...]


@dataclass(frozen=True)
class CommitTree:
    files: list[TrackedFile]
    texts: dict[str, str]
    tests: list[TestSource]


def locks(descriptor: int, kind: int) -> bool:
    try:
        fcntl.flock(descriptor, kind | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@dataclass(frozen=True)
class Failure:
    output: str
    at: float


@dataclass(frozen=True)
class Result:
    path: Path

    def passed(self) -> bool:
        try:
            return self.path.read_text().startswith(PASSED)
        except FileNotFoundError:
            return False

    def failure(self) -> Failure | None:
        try:
            text = self.path.read_text()
            failed_at = self.path.stat().st_mtime
        except FileNotFoundError:
            return None
        if not text.startswith(FAILED):
            return None
        return Failure(text.removeprefix(FAILED), failed_at)

    def keep_flake(self, failure: Failure) -> None:
        kept = FLAKES / self.path.relative_to(RESULTS)
        kept.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", dir=FLAKES, prefix=".", delete=False
        ) as written:
            _ = written.write(failure.output)
        os.utime(written.name, (failure.at, failure.at))
        _ = Path(written.name).replace(kept)

    def is_under_way(self) -> bool:
        try:
            with self.path.open() as held:
                return not locks(held.fileno(), fcntl.LOCK_SH)
        except FileNotFoundError:
            return False

    def wait(self) -> str:
        with self.path.open() as held:
            fcntl.flock(held, fcntl.LOCK_SH)
            return held.read()

    @contextmanager
    def claim(self) -> Generator[int | None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            yield descriptor if locks(descriptor, fcntl.LOCK_EX) else None
        finally:
            os.close(descriptor)

    def drop_older(self) -> None:
        with suppress(FileNotFoundError):
            newest_first = sorted(
                self.path.parent.iterdir(),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for old in newest_first[RESULTS_KEPT_PER_TEST:]:
                old.unlink()


@dataclass(frozen=True)
class TestRun:
    test: PurePosixPath
    result: Result | None


def result_of(repository: Repository, test: PurePosixPath, content: str) -> Result:
    return Result(repository.results / str(test).replace("/", "+") / content)


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], check=True, capture_output=True, text=True
    ).stdout


def suite_of(repository: Repository, test: PurePosixPath) -> Suite:
    for suite in repository.suites:
        if suite.holds(test):
            return suite
    raise ValueError(f"{test} is in no test suite")


def is_test(repository: Repository, path: PurePosixPath) -> bool:
    return any(suite.holds(path) for suite in repository.suites)


def tracked_files(commit: str) -> list[TrackedFile]:
    files: list[TrackedFile] = []
    for line in git("ls-tree", "-r", "--full-tree", commit).splitlines():
        details, path = line.split("\t", 1)
        mode, _, blob = details.split()
        files.append(TrackedFile(PurePosixPath(path), mode, blob))
    return files


def blob_texts(blobs: list[str]) -> dict[str, str]:
    output = subprocess.run(
        ["git", "cat-file", "--batch"],
        input="".join(f"{blob}\n" for blob in blobs).encode(),
        check=True,
        capture_output=True,
    ).stdout
    texts: dict[str, str] = {}
    position = 0
    while position < len(output):
        header_end = output.index(b"\n", position)
        blob, _, size = output[position:header_end].decode().split()
        start = header_end + 1
        texts[blob] = output[start : start + int(size)].decode(errors="replace")
        position = start + int(size) + 1
    return texts


def changed_files(commit: str) -> set[PurePosixPath]:
    named = git(
        "log", "--no-renames", "--name-only", "--format=", commit, "--not", "--remotes"
    )
    return {PurePosixPath(line) for line in named.splitlines() if line != ""}


def is_code(path: PurePosixPath, mode: str) -> bool:
    return (
        mode == EXECUTABLE_MODE
        or path.suffix in CODE_SUFFIXES
        or path.name in SHELL_STARTUP
    )


def short_names(path: PurePosixPath, mode: str) -> set[str]:
    if not is_code(path, mode):
        return set()
    if path.parent == COMMANDS or path.suffix == ".py":
        return {path.name, path.stem}
    return {path.name}


def names_by_file(
    repository: Repository,
    files: list[TrackedFile],
    texts: dict[str, str],
    changed: set[PurePosixPath],
) -> dict[PurePosixPath, set[str]]:
    modes = {file.path: file.mode for file in files}
    names: dict[PurePosixPath, set[str]] = {}
    for file in files:
        if is_test(repository, file.path):
            continue
        if file.mode == LINK_MODE:
            target = PurePosixPath(
                os.path.normpath(file.path.parent / texts[file.blob])
            )
            if is_code(target, modes.get(target, "")):
                names.setdefault(target, set()).add(file.path.name)
        else:
            names.setdefault(file.path, set()).update(short_names(file.path, file.mode))
    for gone in changed - modes.keys():
        names[gone] = short_names(gone, "")
    owners: dict[str, int] = {}
    for file_names in names.values():
        for name in file_names:
            owners[name] = owners.get(name, 0) + 1
    return {
        path: {name for name in file_names if owners[name] == 1}
        for path, file_names in names.items()
    }


def names_it(
    repository: Repository,
    test: TestSource,
    path: PurePosixPath,
    names: set[str],
    *,
    code: bool,
) -> bool:
    folder = suite_of(repository, test.path).folder
    paths = {path, path.relative_to(folder)} if path.is_relative_to(folder) else {path}
    if code and any(
        written.full_match(glob) for written in paths for glob in test.globs
    ):
        return True
    if not any(written in test.text for written in (*map(str, paths), *names)):
        return False
    before_path = r"(?<![\w.-])(?<![\w.-]/)" if code else FROM_THE_REPOSITORY
    patterns = [
        rf"{before_path}{re.escape(str(written))}(?![\w-])" for written in paths
    ]
    patterns += [rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in names]
    return any(re.search(pattern, test.text) is not None for pattern in patterns)


def commit_tree(repository: Repository, commit: str) -> CommitTree:
    files = tracked_files(commit)
    tests = {
        file.path: file.blob
        for file in files
        if is_test(repository, file.path) and file.mode != LINK_MODE
    }
    helpers = [
        file
        for file in files
        if file.mode != LINK_MODE
        and any(suite.helps(file.path) for suite in repository.suites)
    ]
    links = [file.blob for file in files if file.mode == LINK_MODE]
    texts = blob_texts([*tests.values(), *(file.blob for file in helpers), *links])
    return CommitTree(
        files,
        texts,
        [
            with_helpers(repository, test, texts[blob], helpers, texts)
            for test, blob in tests.items()
        ],
    )


def with_helpers(
    repository: Repository,
    test: PurePosixPath,
    text: str,
    helpers: list[TrackedFile],
    texts: dict[str, str],
) -> TestSource:
    named = [
        helper
        for helper in helpers
        if names_it(
            repository,
            TestSource(test, text, ()),
            helper.path,
            short_names(helper.path, helper.mode),
            code=True,
        )
    ]
    if len(named) == 0:
        return TestSource(test, text, tuple(REPOSITORY_GLOB.findall(text)))
    return with_helpers(
        repository,
        test,
        "\n".join([text, *(texts[helper.blob] for helper in named)]),
        [helper for helper in helpers if helper not in named],
        texts,
    )


def covering_tests(
    repository: Repository, tree: CommitTree, changed: set[PurePosixPath]
) -> list[PurePosixPath]:
    modes = {file.path: file.mode for file in tree.files}
    tests = {source.path for source in tree.tests}
    names = names_by_file(repository, tree.files, tree.texts, changed)
    covered = changed & tests
    if repository.every_test_on_code and any(
        is_code(path, modes.get(path, "")) for path in changed - covered
    ):
        covered |= {test for test in tests if not repository.waits_to_be_named(test)}
    for path in changed:
        short = names.get(path, set())
        code = is_code(path, modes.get(path, ""))
        covered |= {
            source.path
            for source in tree.tests
            if source.path not in covered
            and names_it(repository, source, path, short, code=code)
        }
    return sorted(covered)


def tested_contents(
    repository: Repository, tree: CommitTree, tests: list[PurePosixPath]
) -> dict[PurePosixPath, str]:
    names = names_by_file(repository, tree.files, tree.texts, set())
    sources = {source.path: source for source in tree.tests}

    def selects(test: PurePosixPath, file: TrackedFile) -> bool:
        code = is_code(file.path, file.mode)
        return (
            file.path == test
            or (
                repository.every_test_on_code
                and code
                and not is_test(repository, file.path)
                and not repository.waits_to_be_named(test)
            )
            or names_it(
                repository,
                sources[test],
                file.path,
                names.get(file.path, set()),
                code=code,
            )
        )

    return {
        test: hashlib.sha256(
            "\0".join(
                f"{file.mode} {file.blob} {file.path}"
                for file in tree.files
                if selects(test, file)
            ).encode()
        ).hexdigest()
        for test in tests
    }


def snapshot_lock(repository: Repository, commit: str) -> int | None:
    snapshot = repository.snapshots / commit
    try:
        descriptor = os.open(snapshot / ".in-use", os.O_RDONLY)
    except FileNotFoundError:
        return None
    fcntl.lockf(descriptor, fcntl.LOCK_SH)
    if snapshot.is_dir():
        return descriptor
    os.close(descriptor)
    return None


def uncommitted_files(folder: Path) -> list[str]:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line[3:] for line in status.splitlines()]


def say(*lines: str) -> None:
    print(*lines, sep="\n", file=sys.stderr)


def say_uncommitted(working_tree: Path) -> None:
    uncommitted = uncommitted_files(working_tree)
    if len(uncommitted) > 0:
        say(
            "push-tests: these ran in the working tree, whose uncommitted changes the push does not carry:",
            *(f"  {path}" for path in uncommitted),
        )


def run_test(
    repository: Repository, folder: Path, test: PurePosixPath
) -> tuple[bool, list[str]]:
    suite = suite_of(repository, test)
    started = time.monotonic()
    result = subprocess.run(
        suite.command(test.relative_to(suite.folder)),
        cwd=folder / suite.folder,
        env=suite.environment(),
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    took = time.monotonic() - started
    if result.returncode == 0:
        return True, [f"push-tests: {test} passed in {took:.1f}s"]
    return False, [
        result.stdout.rstrip("\n"),
        f"push-tests: {test} FAILED in {took:.1f}s (exit {result.returncode})",
    ]


def paused_for_memory_since(moment: datetime) -> bool:
    try:
        record = cast("JSON", parse_json(MEMORY_EPISODE.read_bytes()))
    except OSError, ValueError:
        return False
    episode = cast("JSON | None", record.get("episode"))
    if episode is None:
        return False
    this_job = (os.getpgrp(), os.environ.get(JOB_STARTED))
    for action in cast("list[JSON]", episode.get("actions", [])):
        job = cast("JSON", action["job"])
        if (
            action["verb"] == "paused"
            and (job["group"], job["started"]) == this_job
            and datetime.fromisoformat(str(action["at"])) >= moment
        ):
            return True
    return False


def runs_once_more(name: str) -> str:
    return f"push-tests: {name} failed after memory-watch paused it because memory was strained, so it runs once more"


def run_test_again_if_paused(
    repository: Repository, folder: Path, run: TestRun
) -> tuple[bool, list[str]]:
    started = datetime.now(UTC)
    passed, lines = run_test(repository, folder, run.test)
    if passed or not paused_for_memory_since(started):
        return passed, lines
    failure = Failure("\n".join(lines), time.time())
    passed, again = run_test(repository, folder, run.test)
    if passed and run.result is not None:
        run.result.keep_flake(failure)
    return passed, [*lines, runs_once_more(str(run.test)), *again]


def run_unless_under_way(
    repository: Repository, folder: Path, run: TestRun
) -> tuple[bool, list[str]]:
    if run.result is None:
        return run_test_again_if_paused(repository, folder, run)
    with run.result.claim() as descriptor:
        if descriptor is None or run.result.passed():
            return True, []
        failure = run.result.failure()
        os.ftruncate(descriptor, 0)
        passed, lines = run_test_again_if_paused(repository, folder, run)
        _ = os.write(
            descriptor, ((PASSED if passed else FAILED) + "\n".join(lines)).encode()
        )
    if passed and failure is not None:
        run.result.keep_flake(failure)
    run.result.drop_older()
    return passed, lines


def refuse(failed: list[PurePosixPath]) -> None:
    say(
        f"push-tests: the push is refused because {', '.join(map(str, failed))} failed. Fix the failure and push again."
    )


def run_tests(
    repository: Repository, folder: Path, runs: list[TestRun]
) -> list[PurePosixPath]:
    failed: list[PurePosixPath] = []
    largest_first = sorted(
        runs, key=lambda run: (folder / run.test).stat().st_size, reverse=True
    )
    with ThreadPoolExecutor(max_workers=TESTS_AT_ONCE) as pool:
        outcomes = pool.map(
            partial(run_unless_under_way, repository, folder), largest_first
        )
        for run, (passed, lines) in zip(largest_first, outcomes, strict=True):
            if len(lines) > 0:
                say(*lines)
            if not passed:
                failed.append(run.test)
    return failed


def report(failed: list[PurePosixPath]) -> int:
    for test in failed:
        print(test, flush=True)
    return min(len(failed), 1)


def contains(newer: str, older: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", older, newer],
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )


@dataclass(frozen=True)
class Destination:
    url: str = ""
    ref: str = ""
    tracking: str = ""


@dataclass(frozen=True)
class WaitingPush:
    path: Path
    commit: str
    destination: Destination
    git: int
    tests: dict[str, str]

    def is_on_the_remote(self) -> bool:
        return self.destination.tracking != "" and contains(
            self.destination.tracking, self.commit
        )

    def is_carried_by(self, commit: str, destination: Destination) -> bool:
        return (
            destination.ref != ""
            and self.destination == destination
            and self.commit != commit
            and contains(commit, self.commit)
        )

    def tell(self, news: JSON) -> None:
        with suppress(FileNotFoundError):
            descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND)
            try:
                _ = os.write(descriptor, f"{json.dumps(news)}\n".encode())
            finally:
                os.close(descriptor)


def waiting_pushes(repository: Repository) -> list[WaitingPush]:
    found: list[WaitingPush] = []
    for path in (LINE / repository.name).glob("[0-9]*"):
        with suppress(FileNotFoundError), path.open("rb") as place:
            if locks(place.fileno(), fcntl.LOCK_SH):
                path.unlink()
                continue
            record = cast("JSON", parse_json(place.readline()))
            found.append(
                WaitingPush(
                    path,
                    str(record["commit"]),
                    Destination(**cast("dict[str, str]", record["destination"])),
                    cast("int", record["git"]),
                    cast("dict[str, str]", record["tests"]),
                )
            )
    return found


def newest_carrying(
    push: WaitingPush, waiting: list[WaitingPush]
) -> WaitingPush | None:
    return max(
        (
            other
            for other in waiting
            if push.is_carried_by(other.commit, other.destination)
        ),
        key=lambda other: int(
            git("rev-list", "--count", f"{push.commit}..{other.commit}")
        ),
        default=None,
    )


def tell_carried(repository: Repository, commit: str, destination: Destination) -> None:
    for push in waiting_pushes(repository):
        if push.is_carried_by(commit, destination):
            push.tell({"carrier": os.getppid()})


class Place:
    def __init__(self, push: WaitingPush, news: TextIO, queue: select.kqueue) -> None:
        self.push: WaitingPush = push
        self.news: TextIO = news
        self.queue: select.kqueue = queue
        self.carriers: set[int] = set()
        self.started: bool = False
        self.tested: list[PurePosixPath] | None = None

    def watch_exit(self, pid: int) -> bool:
        if pid == LAUNCHD:
            return False
        try:
            _ = self.queue.control(
                [
                    select.kevent(
                        pid,
                        filter=select.KQ_FILTER_PROC,
                        flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                        fflags=select.KQ_NOTE_EXIT,
                    )
                ],
                0,
            )
        except ProcessLookupError:
            return False
        return True

    def read_news(self) -> None:
        for line in self.news:
            match cast("JSON", parse_json(line.encode())):
                case {"started": True}:
                    self.started = True
                case {"carrier": int(pid)}:
                    if self.watch_exit(pid):
                        self.carriers.add(pid)
                case {"failed": list(failed)}:
                    self.tested = [
                        PurePosixPath(str(test))
                        for test in cast("list[object]", failed)
                    ]
                case news:
                    raise ValueError(f"{self.push.path} holds unknown news: {news}")

    def wait(self) -> set[int]:
        ended = {
            event.ident
            for event in self.queue.control(None, EVENTS_PER_WAKE)
            if event.filter == select.KQ_FILTER_PROC
        }
        self.carriers -= ended
        self.read_news()
        return ended

    def wait_for_carriers(self) -> None:
        self.read_news()
        while len(self.carriers) > 0:
            _ = self.wait()

    def take_turn(
        self, repository: Repository, folder: Path, tests: list[str]
    ) -> tuple[int, list[PurePosixPath]]:
        self.started = False
        self.tested = None
        with subprocess.Popen(
            [
                HEAVY,
                "--pre-push",
                __file__,
                "--turn",
                self.push.path,
                repository.name,
                folder,
                *tests,
            ],
            stdout=subprocess.PIPE,
            text=True,
        ) as heavy:
            runs = self.watch_exit(heavy.pid)
            while runs:
                landed = self.push.is_on_the_remote()
                self.read_news()
                if not self.started and (landed or self.tested is not None):
                    heavy.terminate()
                    _ = heavy.wait()
                    failed = [] if self.tested is None else self.tested
                    return min(len(failed), 1), failed
                runs = heavy.pid not in self.wait()
            said, _ = heavy.communicate()
        failed = [PurePosixPath(test) for test in said.splitlines()]
        return heavy.returncode, failed


@contextmanager
def place_in_line(
    repository: Repository,
    commit: str,
    destination: Destination,
    results: dict[PurePosixPath, Result],
) -> Generator[Place]:
    folder = LINE / repository.name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / str(os.getpid())
    joining = path.with_name(f".{path.name}")
    push = WaitingPush(
        path,
        commit,
        destination,
        os.getppid(),
        {str(test): result.path.name for test, result in results.items()},
    )
    with joining.open("w+") as news, closing(select.kqueue()) as queue:
        fcntl.flock(news, fcntl.LOCK_EX)
        print(
            json.dumps(
                {
                    "commit": push.commit,
                    "destination": vars(destination),
                    "git": push.git,
                    "tests": push.tests,
                }
            ),
            file=news,
            flush=True,
        )
        _ = joining.rename(path)
        _ = queue.control(
            [
                select.kevent(
                    news.fileno(),
                    filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND,
                )
            ],
            0,
        )
        try:
            yield Place(push, news, queue)
        finally:
            path.unlink(missing_ok=True)


def run_newest(
    repository: Repository, own: WaitingPush, newest: WaitingPush
) -> list[PurePosixPath] | None:
    lock = snapshot_lock(repository, newest.commit)
    if lock is None:
        return None
    try:
        say(
            f"push-tests: running the tests of {newest.commit[:8]}, a newer push in line that contains {own.commit[:8]}"
        )
        failed = run_tests(
            repository,
            repository.snapshots / newest.commit,
            [
                TestRun(
                    PurePosixPath(test),
                    result_of(repository, PurePosixPath(test), content),
                )
                for test, content in newest.tests.items()
            ],
        )
    finally:
        os.close(lock)
    return failed


def run_turn(
    path: Path, repository: Repository, folder: Path, runs: list[TestRun]
) -> int:
    waiting = waiting_pushes(repository)
    own = next((push for push in waiting if push.path == path), None)
    if own is None:
        say("push-tests: the push that asked for these tests is gone, so none ran")
        return 1
    own.tell({"started": True})
    if own.is_on_the_remote():
        return 0
    newest = newest_carrying(own, waiting)
    failed = None if newest is None else run_newest(repository, own, newest)
    if newest is None or failed is None:
        return report(run_tests(repository, folder, runs))
    if len(failed) == 0:
        own.tell({"carrier": newest.git})
    newest.tell({"failed": list(map(str, failed))})
    if len(failed) == 0:
        return 0
    shared = [
        run.test
        for run in runs
        if run.test in failed
        and run.result is not None
        and newest.tests[str(run.test)] == run.result.path.name
    ]
    if len(shared) > 0:
        return report(shared)
    say(
        f"push-tests: {newest.commit[:8]} can't carry {own.commit[:8]}, so its own tests run"
    )
    return report(run_tests(repository, folder, runs))


def run_in_heavy(
    repository: Repository, folder: Path, tests: list[str]
) -> tuple[int, list[PurePosixPath]]:
    result = subprocess.run(
        [HEAVY, "--pre-push", __file__, "--run", repository.name, folder, *tests],
        check=False,
        stdout=subprocess.PIPE,
        text=True,
    )
    failed = [PurePosixPath(test) for test in result.stdout.splitlines()]
    if len(failed) > 0:
        refuse(failed)
    return result.returncode, failed


def say_failures(
    results: dict[PurePosixPath, Result], failed: list[PurePosixPath]
) -> None:
    for test in failed:
        failure = results[test].failure()
        if failure is not None:
            say(failure.output)


def pass_each(
    repository: Repository,
    snapshot: Path,
    results: dict[PurePosixPath, Result],
    place: Place,
) -> tuple[int, list[PurePosixPath]]:
    while True:
        place.wait_for_carriers()
        if place.push.is_on_the_remote():
            say(
                f"push-tests: {snapshot.name[:8]} is already on the remote's {place.push.destination.ref}, in a newer push that contains it. Nothing is left to push."
            )
            return 1, []
        left = {test: result for test, result in results.items() if not result.passed()}
        if len(left) == 0:
            return 0, []
        free = [
            f"{test}={result.path.name}"
            for test, result in left.items()
            if not result.is_under_way()
        ]
        if len(free) > 0:
            status, failed = place.take_turn(repository, snapshot, free)
            if place.tested is not None:
                say_failures(results, failed)
            if len(failed) > 0:
                refuse(failed)
            if status != 0:
                return status, failed
            continue
        test, result = next(iter(left.items()))
        say(f"push-tests: waiting for another push's run of {test} on the same content")
        ended = result.wait()
        if ended.startswith(FAILED):
            say(ended.removeprefix(FAILED))
            refuse([test])
            return 1, [test]


def pass_snapshot(
    repository: Repository,
    snapshot: Path,
    results: dict[PurePosixPath, Result],
    destination: Destination,
) -> int:
    repository.results.mkdir(parents=True, exist_ok=True)
    submission = repository.results / f".{snapshot.name}"
    while True:
        with submission.open("a+") as held:
            if not locks(held.fileno(), fcntl.LOCK_EX):
                say(f"push-tests: waiting for another push of {snapshot.name[:8]}")
                fcntl.flock(held, fcntl.LOCK_EX)
            if os.fstat(held.fileno()).st_nlink > 0:
                try:
                    _ = held.truncate(0)
                    with place_in_line(
                        repository, snapshot.name, destination, results
                    ) as place:
                        status, failed = pass_each(repository, snapshot, results, place)
                    for test in failed:
                        print(results[test].path, file=held)
                    return status
                finally:
                    submission.unlink()
            _ = held.seek(0)
            failures = set(held.read().splitlines())
            shared = [
                test for test, result in results.items() if str(result.path) in failures
            ]
            if len(shared) > 0:
                say_failures(results, shared)
                refuse(shared)
                return 1
            if all(result.passed() for result in results.values()):
                return 0


def outside_git() -> dict[str, str]:
    return {
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    }


def check_snapshot(
    name: str,
    commit: str,
    command: list[str],
    modules: Path | None = None,
    paths: tuple[str, ...] = (),
) -> bool:
    with tempfile.TemporaryDirectory() as home:
        checkout = Path(home) / "Code" / name
        checkout.mkdir(parents=True)
        archive = subprocess.run(
            ["git", "archive", commit, "--", *paths], check=True, capture_output=True
        )
        _ = subprocess.run(
            ["tar", "-x", "-C", checkout], input=archive.stdout, check=True
        )
        dotfiles = checkout.with_name(DOTFILES.name)
        if name != DOTFILES.name:
            dotfiles.symlink_to(Path.home() / "Code" / DOTFILES.name)
        (Path(home) / ".config").symlink_to(dotfiles / ".config")
        for listing in (["init", "--quiet"], ["add", "--all"]):
            _ = subprocess.run(
                ["git", "-C", checkout, *listing], env=outside_git(), check=True
            )
        if modules is not None:
            (checkout / "node_modules").symlink_to(modules)
        checked = subprocess.run(
            command,
            cwd=checkout,
            env={**outside_git(), "RAYON_NUM_THREADS": "2", "GOMAXPROCS": "2"},
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    if checked.returncode == 0:
        return True
    script = " ".join(command).removeprefix("./")
    say(
        checked.stdout.replace(f"{checkout}/", "").rstrip("\n"),
        f"push-tests: the push is refused because {script} failed on {commit[:8]}. Fix the failure and push again.",
    )
    return False


class StaticCheck(StrEnum):
    BIOME = "--biome"
    BUN = "--bun-check"
    CLIPPY = "--clippy"
    PYTHON = "--python"
    PYTHON_COMPILE = "--python-compile"
    BLOOD = "--blood"


def check_blood_packages() -> int:
    compiler = Path.home() / ".blood/bin/blood"
    if not compiler.is_file():
        say(f"push-tests: install Blood at {compiler} before checking Blood packages")
        return 1
    packages = sorted(Path.cwd().rglob("package.blood"))
    if len(packages) == 0:
        say("push-tests: no package.blood in the pushed revision")
        return 1
    for package in packages:
        for action in ("check", "lint"):
            result = subprocess.run(
                [compiler, action],
                cwd=package.parent,
                env={**os.environ, "BLOOD_JOBS": "2"},
                check=False,
            )
            if result.returncode != 0:
                say(
                    f"push-tests: blood {action} failed for {package.relative_to(Path.cwd())}"
                )
                return result.returncode
    return 0


def check_static_push(mode: StaticCheck, commit: str, working_tree: Path) -> int:
    modules = None
    paths: tuple[str, ...] = ()
    heavy = [str(HEAVY), "--pre-push"]
    if (
        mode in {StaticCheck.BIOME, StaticCheck.BUN}
        and git("ls-tree", "--name-only", "--full-tree", commit, "biome.jsonc") == ""
    ):
        say(f"push-tests: {commit[:8]} has no biome.jsonc for the shared lint policy")
        return 1
    match mode:
        case StaticCheck.BIOME:
            command = ["biome", "check", "--error-on-warnings", "."]
        case StaticCheck.BUN:
            modules = working_tree / "node_modules"
            if not modules.is_dir():
                say("push-tests: run bun install before checking the project")
                return 1
            command = [*heavy, "bun", "run", "check"]
        case StaticCheck.CLIPPY:
            command = [
                *heavy,
                "cargo",
                "clippy",
                "--locked",
                "--jobs=2",
                "--target-dir",
                str(working_tree / "target"),
            ]
        case StaticCheck.PYTHON_COMPILE:
            paths = (":(glob)**/*.py",)
            command = [PYTHON, "-Werror", "-m", "compileall", "-q", "-j", "2", "."]
        case StaticCheck.PYTHON:
            paths = (":(glob)**/*.py*", "pyrefly.toml")
            command = [
                "/bin/sh",
                "-ec",
                "ruff check . && ruff format --check . && pyrefly check .",
            ]
        case StaticCheck.BLOOD:
            command = [*heavy, str(Path(__file__).resolve()), "--blood-packages"]
        case _:
            assert_never(mode)
    if not check_snapshot(working_tree.name, commit, command, modules, paths):
        return 1
    say(f"push-tests: {working_tree.name} checks passed on {commit[:8]}")
    return 0


def check_push(
    repository: Repository, commit: str, working_tree: Path, destination: Destination
) -> int:
    script = repository.quick_checks
    if git(
        "ls-tree", "--name-only", "--full-tree", commit, script
    ) != "" and not check_snapshot(repository.name, commit, [f"./{script}"]):
        return 1
    lock = snapshot_lock(repository, commit)
    try:
        tree = commit_tree(repository, commit)
        tests = covering_tests(repository, tree, changed_files(commit))
        if len(tests) == 0:
            say(f"push-tests: no test covers what {commit[:8]} changes")
            return 0
        if lock is None:
            say(
                f"push-tests: running the {len(tests)} test(s) that cover {commit[:8]}, in the working tree, since it has no snapshot"
            )
            status, _ = run_in_heavy(repository, working_tree, list(map(str, tests)))
            if status != 0:
                say_uncommitted(working_tree)
            return status
        results = {
            test: result_of(repository, test, content)
            for test, content in tested_contents(repository, tree, tests).items()
        }
        passed = sum(result.passed() for result in results.values())
        if passed > 0:
            say(
                f"push-tests: {passed} of the {len(results)} test(s) that cover {commit[:8]} already passed on the same content"
            )
        if passed < len(results):
            say(
                f"push-tests: running the {len(results) - passed} test(s) that cover {commit[:8]}, in its snapshot"
            )
            return pass_snapshot(
                repository, repository.snapshots / commit, results, destination
            )
        return 0
    finally:
        if lock is not None:
            os.close(lock)


def is_as_committed(working_tree: Path, tree: str) -> bool:
    return (
        git("rev-parse", "HEAD^{tree}").strip() == tree
        and len(uncommitted_files(working_tree)) == 0
    )


def links_lead_somewhere(commit: str) -> bool:
    links = subprocess.run(
        [sys.executable, Path(__file__).with_name("markdown-links.py"), commit],
        env=outside_git(),
        check=False,
        stdout=sys.stderr,
    )
    if links.returncode != 0:
        refuse([PurePosixPath("markdown-links.py")])
    return links.returncode == 0


def check_status(folder: Path) -> int:
    return subprocess.run([folder / CARGO_CHECK], cwd=folder, check=False).returncode


def run_check(folder: Path) -> int:
    started = datetime.now(UTC)
    status = check_status(folder)
    if status == 0 or not paused_for_memory_since(started):
        return status
    say(runs_once_more(f"./{CARGO_CHECK}"))
    return check_status(folder)


def cargo_check_inputs(working_tree: Path, tree: str) -> str:
    home = Path.home()
    policies = [home / ".cargo/bin/cargo-clippy"]
    if working_tree.name == "session-guard":
        policies.append(home / ".config/biome/biome.jsonc")
    digest = hashlib.sha256(tree.encode())
    for policy in policies:
        try:
            content = policy.read_bytes()
        except FileNotFoundError:
            digest.update(b"missing")
        else:
            digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()


def check_cargo_push(commit: str, working_tree: Path) -> int:
    if not links_lead_somewhere(commit):
        return 1
    if git("ls-tree", "--name-only", "--full-tree", commit, CARGO_CHECK) == "":
        return 0
    if all(path.suffix == ".md" for path in changed_files(commit)):
        say(f"push-tests: {commit[:8]} changes only prose")
        return 0
    tree = git("rev-parse", f"{commit}^{{tree}}").strip()
    inputs = cargo_check_inputs(working_tree, tree)
    result = Result(RESULTS / working_tree.name / CARGO_CHECK / inputs)
    if result.passed():
        say(f"push-tests: ./{CARGO_CHECK} already passed on the same content")
        return 0
    before = is_as_committed(working_tree, tree)
    say(f"push-tests: running ./{CARGO_CHECK} in the working tree")
    failure = result.failure()
    output: list[str] = []
    with subprocess.Popen(
        [HEAVY, "--pre-push", __file__, "--check", working_tree],
        cwd=working_tree,
        env=outside_git(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as check:
        while check.stdout is not None and (line := check.stdout.readline()) != "":
            output.append(line)
            print(line, end="", file=sys.stderr, flush=True)
    passed = check.returncode == 0
    once_more = runs_once_more(f"./{CARGO_CHECK}") + "\n"
    if once_more in output:
        failure = Failure("".join(output[: output.index(once_more)]), time.time())
    if (
        before
        and is_as_committed(working_tree, tree)
        and inputs == cargo_check_inputs(working_tree, tree)
    ):
        result.path.parent.mkdir(parents=True, exist_ok=True)
        _ = result.path.write_text(PASSED if passed else FAILED + "".join(output))
        if passed and failure is not None:
            result.keep_flake(failure)
        result.drop_older()
    if passed:
        return 0
    refuse([PurePosixPath(CARGO_CHECK)])
    say_uncommitted(working_tree)
    return 1


def workflows_parse(commit: str) -> bool:
    changed = [str(path) for path in changed_files(commit) if WORKFLOWS in path.parents]
    kept = [
        path
        for path in sorted(changed)
        if git("ls-tree", "--name-only", "--full-tree", commit, path) != ""
    ]
    broken = [
        PurePosixPath(path)
        for path in kept
        if subprocess.run(
            [
                "/usr/bin/ruby",
                "-ryaml",
                "-e",
                "YAML.parse($stdin.read, filename: ARGV[0])",
                path,
            ],
            input=git("show", f"{commit}:{path}"),
            text=True,
            check=False,
            stdout=sys.stderr,
        ).returncode
        != 0
    ]
    if len(broken) > 0:
        refuse(broken)
    return len(broken) == 0


def is_behind(commit: str, remote_commit: str) -> bool:
    return remote_commit != NO_COMMIT and not contains(commit, remote_commit)


def runs_named(repository: Repository, arguments: list[str]) -> list[TestRun]:
    return [
        TestRun(
            PurePosixPath(test),
            None
            if content == ""
            else result_of(repository, PurePosixPath(test), content),
        )
        for test, _, content in (argument.partition("=") for argument in arguments)
    ]


def main() -> int:
    if sys.argv[1:2] == ["--run"]:
        repository = REPOSITORIES[sys.argv[2]]
        return report(
            run_tests(
                repository, Path(sys.argv[3]), runs_named(repository, sys.argv[4:])
            )
        )
    if sys.argv[1:2] == ["--turn"]:
        repository = REPOSITORIES[sys.argv[3]]
        return run_turn(
            Path(sys.argv[2]),
            repository,
            Path(sys.argv[4]),
            runs_named(repository, sys.argv[5:]),
        )
    if sys.argv[1:2] == ["--blood-packages"]:
        return check_blood_packages()
    if sys.argv[1:2] == ["--check"]:
        return run_check(Path(sys.argv[2]))
    if sys.argv[1:2] == ["--covering"]:
        repository, commit = REPOSITORIES[sys.argv[2]], sys.argv[3]
        changed = {PurePosixPath(line) for line in sys.stdin.read().splitlines()}
        covering = covering_tests(repository, commit_tree(repository, commit), changed)
        print(*covering, sep="\n")
        return 0
    return check_refs(*sys.argv[1:3])


def destination_of(remote: str, url: str, refs: list[list[str]]) -> Destination:
    if len(refs) != 1:
        return Destination()
    ref = refs[0][2]
    branch = ref.removeprefix("refs/heads/")
    return Destination(url, ref, f"refs/remotes/{remote}/{branch}")


def check_snapshot_push(
    repository: Repository, commit: str, working_tree: Path, destination: Destination
) -> int:
    status = check_push(repository, commit, working_tree, destination)
    if status == 0:
        tell_carried(repository, commit, destination)
    return status


def check_refs(mode: str = "", url: str = "") -> int:
    working_tree = Path(git("rev-parse", "--show-toplevel").strip())
    repository = REPOSITORIES.get(working_tree.name, DOTFILES)
    refs = [line.split() for line in sys.stdin]
    pushed = dict.fromkeys(ref[1] for ref in refs if ref[1] != NO_COMMIT)
    for ref in refs:
        if ref[1] != NO_COMMIT and is_behind(ref[1], ref[3]):
            say(
                f"push-tests: the remote's {ref[2]} has commits this push lacks, so GitHub would reject it. Pull first, then push again; no test ran."
            )
            return 1
    if not all(workflows_parse(commit) for commit in pushed):
        return 1
    if mode in StaticCheck:
        return max(
            (
                check_static_push(StaticCheck(mode), commit, working_tree)
                for commit in pushed
            ),
            default=0,
        )
    return max(
        (
            check_cargo_push(commit, working_tree)
            if working_tree.name in CARGO_PROJECTS
            else check_snapshot_push(
                repository, commit, working_tree, destination_of(mode, url, refs)
            )
            for commit in pushed
        ),
        default=0,
    )


if __name__ == "__main__":
    sys.exit(main())
