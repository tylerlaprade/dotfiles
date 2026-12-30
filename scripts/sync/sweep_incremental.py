from __future__ import annotations

import fcntl
import os
import re
import stat
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

BLOBS = ("dep-graph.bin", "query-cache.bin", "work-products.bin")
FINAL = re.compile(r"(s-[a-z0-9]{10}-[a-z0-9]{7})-[a-z0-9]{25}")
DEPTH = 10


@contextmanager
def regular(parent: int, name: str) -> Generator[int]:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(name)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def locked(parent: int, name: str) -> Generator[None]:
    with regular(parent, name) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def built_here(profile: Path, folder: int, files: list[str], cutoff: float) -> bool:
    found = False
    for name in files:
        if name.endswith(".d"):
            with regular(folder, name) as fd:
                if os.fstat(fd).st_mtime >= cutoff:
                    return False
                found |= os.read(fd, 4096).startswith(os.fsencode(profile) + b"/")
    return found


def sweep_session(folder: int, cutoff: float) -> int:
    total = 0
    for name in BLOBS:
        with regular(folder, name) as fd:
            info = os.fstat(fd)
            if (
                info.st_mtime >= cutoff
                or info.st_nlink != 1
                or os.read(fd, 4) != b"RSIC"
            ):
                return 0
            total += info.st_blocks * 512
    for name in BLOBS:
        os.unlink(name, dir_fd=folder)
    return total


def sweep_profile(folder: int, cutoff: float, deadline: float) -> int:
    total = 0
    for path, dirs, files, fd in os.fwalk("incremental", dir_fd=folder):
        if time.monotonic() >= deadline:
            break
        if path == "incremental":
            dirs[:] = [
                d for d in dirs if re.fullmatch(r"\w+-[a-z0-9]{13}", d) is not None
            ]
            continue
        sessions = dirs.copy()
        dirs.clear()
        if len(sessions) != 1 or (match := FINAL.fullmatch(sessions[0])) is None:
            continue
        lock = match[1] + ".lock"
        if files != [lock]:
            continue
        with suppress(OSError), locked(fd, lock):
            for _, _, _, session in os.fwalk(sessions[0], dir_fd=fd):
                total += sweep_session(session, cutoff)
                break
    return total


def sweep(state: Path) -> int:
    if state.parent.is_symlink() or not state.is_dir(follow_symlinks=False):
        return 0
    deadline = time.monotonic() + 60
    cutoff = time.time() - 14 * 86400
    total = 0
    for path, dirs, files, fd in os.fwalk(state):
        if time.monotonic() >= deadline:
            break
        profile = Path(path)
        if profile == state:
            dirs[:] = [d for d in dirs if d == "agents" or d.startswith("go2rust")]
        elif ".git" in dirs or ".git" in files:
            dirs.clear()
        elif profile.name in {"debug", "release"} and ".cargo-build-lock" in files:
            dirs.clear()
            with suppress(OSError), locked(fd, ".cargo-build-lock"):
                if built_here(profile, fd, files, cutoff):
                    total += sweep_profile(fd, cutoff, deadline)
        elif len(profile.relative_to(state).parts) >= DEPTH:
            dirs.clear()
        else:
            dirs[:] = [
                d
                for d in dirs
                if not d.startswith(".")
                and d.lower()
                not in {"fixture", "fixtures", "src", "tests", "node_modules"}
            ]
    return total


if __name__ == "__main__":
    print(
        f"Removed {sweep(Path.home() / '.local/state')} bytes of incremental Rust caches"
    )
