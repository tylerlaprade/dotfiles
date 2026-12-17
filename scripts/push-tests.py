#!/opt/homebrew/bin/python3
"""Usage: push-tests REMOTE URL < git's pre-push ref lines
       push-tests --run REPOSITORY FOLDER TEST...

Git's pre-push hook for ~/Code/dotfiles and ~/Code/agents (hook.push-tests in .config/git/dotfiles.gitconfig and
agents.gitconfig). Before a push goes out,
it runs the tests that cover the files the push changes and refuses the push when one fails, so a break shows here
instead of as a red CI run.

A test covers a changed file when the test, as the pushed commit has it, names the file. Code (an executable, a file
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
changes any code besides tests runs every test, three at a time, and a push of tests, data or prose runs only what
covers it. A push whose remote branch has commits the push lacks is refused before any test runs, from the remote
commit git hands the hook.

The tests run in the pushed commit's snapshot, which repo-snapshot.sh extracts as each commit lands, under a shared
lock on its .in-use file so that a newer commit's snapshot never prunes it mid-run. So they test exactly what is
pushed, and other sessions' uncommitted edits play no part. When that snapshot is missing, they run in the working
tree, and a failure there names the working tree's uncommitted files. With --run, it runs the tests it is given, of
REPOSITORY, in FOLDER; the hook runs that inside one heavy job, so the tests wait their turn instead of crowding the Mac.
"""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath

HEAVY = Path(__file__).resolve().parent / "bin" / "heavy"
PYTHON = "/opt/homebrew/bin/python3"
COMMANDS = PurePosixPath("scripts/bin")
ROOT = PurePosixPath(".")
CODE_SUFFIXES = {".py", ".sh", ".zsh", ".swift", ".lua", ".ts", ".tsx", ".jq"}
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


@dataclass(frozen=True)
class Suite:
    folder: PurePosixPath
    pattern: str
    discovered: bool = False
    python_path: str | None = None

    def holds(self, path: PurePosixPath) -> bool:
        return path.parent == self.folder / "tests" and path.match(self.pattern)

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
        outside_git = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("GIT_")
        }
        imports = {} if self.python_path is None else {"PYTHONPATH": self.python_path}
        return {**outside_git, "PYTHONDONTWRITEBYTECODE": "1", **imports}


@dataclass(frozen=True)
class Repository:
    name: str
    suites: tuple[Suite, ...]
    every_test_on_code: bool
    workers: int

    @property
    def snapshots(self) -> Path:
        return Path.home() / ".local" / "share" / self.name


DOTFILES = Repository(
    "dotfiles",
    (
        Suite(ROOT, "*.py"),
        Suite(ROOT, "*.zsh"),
        Suite(
            PurePosixPath(".agents/skills/recall"),
            "test_*.py",
            discovered=True,
            python_path="scripts",
        ),
    ),
    every_test_on_code=False,
    workers=1,
)
AGENTS = Repository(
    "agents",
    (Suite(ROOT, "test_*.py", discovered=True),),
    every_test_on_code=True,
    workers=3,
)
REPOSITORIES = {repository.name: repository for repository in (DOTFILES, AGENTS)}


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
    before_path = r"(?<![\w.-])(?<![\w.-]/)" if code else FROM_THE_REPOSITORY
    patterns = [
        rf"{before_path}{re.escape(str(written))}(?![\w-])" for written in paths
    ]
    patterns += [rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in names]
    return any(re.search(pattern, test.text) is not None for pattern in patterns)


def covering_tests(
    repository: Repository, commit: str, changed: set[PurePosixPath]
) -> list[PurePosixPath]:
    files = tracked_files(commit)
    modes = {file.path: file.mode for file in files}
    tests = {
        file.path: file.blob
        for file in files
        if is_test(repository, file.path) and file.mode != LINK_MODE
    }
    links = [file.blob for file in files if file.mode == LINK_MODE]
    texts = blob_texts([*tests.values(), *links])
    names = names_by_file(repository, files, texts, changed)
    sources = [
        TestSource(test, texts[blob], tuple(REPOSITORY_GLOB.findall(texts[blob])))
        for test, blob in tests.items()
    ]
    covered = {path for path in changed if path in tests}
    if repository.every_test_on_code and any(
        is_code(path, modes.get(path, "")) for path in changed - covered
    ):
        return sorted(tests)
    for path in changed - covered:
        short = names.get(path, set())
        code = is_code(path, modes.get(path, ""))
        covered |= {
            source.path
            for source in sources
            if names_it(repository, source, path, short, code=code)
        }
    return sorted(covered)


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


def run_tests(repository: Repository, folder: Path, tests: list[PurePosixPath]) -> int:
    failed: list[str] = []
    largest_first = sorted(
        tests, key=lambda test: (folder / test).stat().st_size, reverse=True
    )
    with ThreadPoolExecutor(max_workers=repository.workers) as pool:
        outcomes = pool.map(partial(run_test, repository, folder), largest_first)
        for test, (passed, lines) in zip(largest_first, outcomes, strict=True):
            say(*lines)
            if not passed:
                failed.append(str(test))
    if len(failed) == 0:
        return 0
    say(
        f"push-tests: the push is refused because {', '.join(failed)} failed. Fix the failure and push again."
    )
    if not folder.is_relative_to(repository.snapshots):
        uncommitted = uncommitted_files(folder)
        if len(uncommitted) > 0:
            say(
                "push-tests: these ran in the working tree, whose uncommitted changes the push does not carry:"
            )
            say(*(f"  {path}" for path in uncommitted))
    return 1


def check_push(repository: Repository, commit: str, working_tree: Path) -> int:
    lock = snapshot_lock(repository, commit)
    try:
        tests = covering_tests(repository, commit, changed_files(commit))
        if len(tests) == 0:
            say(f"push-tests: no test covers what {commit[:8]} changes")
            return 0
        folder = working_tree if lock is None else repository.snapshots / commit
        where = (
            "the working tree, since it has no snapshot"
            if lock is None
            else "its snapshot"
        )
        say(
            f"push-tests: running the {len(tests)} test(s) that cover {commit[:8]}, in {where}"
        )
        return subprocess.run(
            [HEAVY, __file__, "--run", repository.name, folder, *map(str, tests)],
            check=False,
        ).returncode
    finally:
        if lock is not None:
            os.close(lock)


def is_behind(commit: str, remote_commit: str) -> bool:
    return (
        remote_commit != NO_COMMIT
        and subprocess.run(
            ["git", "merge-base", "--is-ancestor", remote_commit, commit],
            check=False,
            capture_output=True,
        ).returncode
        != 0
    )


def main() -> int:
    if sys.argv[1:2] == ["--run"]:
        return run_tests(
            REPOSITORIES[sys.argv[2]],
            Path(sys.argv[3]),
            [PurePosixPath(test) for test in sys.argv[4:]],
        )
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
    return max(
        (check_push(repository, commit, working_tree) for commit in pushed), default=0
    )


if __name__ == "__main__":
    sys.exit(main())
