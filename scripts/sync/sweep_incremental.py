from __future__ import annotations

import fcntl
import os
import re
import secrets
import stat
import subprocess
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

BLOBS = ("dep-graph.bin", "query-cache.bin", "work-products.bin")
FINAL = re.compile(r"(s-[a-z0-9]{10}-[a-z0-9]{7})-[a-z0-9]{25}")
DEPTH = 10
VERSION = re.compile(
    rb"(\d+\.\d+\.\d+)(?:-(nightly|beta(?:\.\d+)?))? \([a-f0-9]{9} \d{4}-\d{2}-\d{2}\)"
)
PROFILE_LOCKS = (".cargo-lock", ".cargo-build-lock", ".cargo-artifact-lock")
GIB = 1024**3
METADATA_LENGTH_OFFSET = 40
RSIC_PREFIX = 3
PACKAGE, HASH, OUT = 2, 3, 4


@dataclass(frozen=True)
class Compilers:
    stable: tuple[int, ...]
    installed: set[bytes]

    def retired(self, identity: bytes) -> bool:
        match = VERSION.fullmatch(identity)
        return (
            match is not None
            and match[2] is None
            and identity.partition(b" ")[0] not in self.installed
            and tuple(map(int, match[1].split(b"."))) < self.stable
        )


def compilers(home: Path) -> Compilers | None:
    tools = Path(os.environ.get("RUSTUP_HOME", home / ".rustup")) / "toolchains"
    installed: set[bytes] = set()
    stable: set[bytes] = set()
    if not tools.is_dir():
        return None
    deadline = time.monotonic() + 10
    for tool in tools.iterdir():
        if tool.is_symlink() or time.monotonic() >= deadline:
            return None
        try:
            output = subprocess.check_output([tool / "bin/rustc", "-V"], timeout=3)
        except OSError, subprocess.SubprocessError:
            return None
        match = VERSION.fullmatch(output.strip().removeprefix(b"rustc "))
        if match is None:
            return None
        installed.add(match[1])
        if tool.name.startswith("stable-") and match[2] is None:
            stable.add(match[1])
    if len(stable) != 1:
        return None
    return Compilers(tuple(map(int, stable.pop().split(b"."))), installed)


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


def built_here(
    profile: Path,
    folder: int,
    files: list[str],
    cutoff: float,
    *,
    original: Path | None = None,
) -> bool:
    origins = tuple(os.fsencode(p) + b"/" for p in (profile, original) if p is not None)
    found = False
    for name in files:
        if name.endswith(".d"):
            with regular(folder, name) as fd:
                if os.fstat(fd).st_mtime >= cutoff:
                    return False
                found |= os.read(fd, 4096).startswith(origins)
    return found


def sweep_session(folder: int, cutoff: float, tools: Compilers | None) -> int:
    total = 0
    identities: set[bytes] = set()
    for name in BLOBS:
        with regular(folder, name) as fd:
            info = os.fstat(fd)
            if (
                info.st_mtime >= cutoff
                or info.st_nlink != 1
                or os.read(fd, 4) != b"RSIC"
            ):
                return 0
            if tools is not None:
                header = os.read(fd, 96)
                if (
                    len(header) < RSIC_PREFIX
                    or header[:2] != b"\0\0"
                    or len(header) < RSIC_PREFIX + header[2]
                ):
                    return 0
                identities.add(header[RSIC_PREFIX : RSIC_PREFIX + header[2]])
            total += info.st_blocks * 512
    if tools is not None and (
        len(identities) != 1 or not tools.retired(identities.pop())
    ):
        return 0
    for name in BLOBS:
        try:
            os.unlink(name, dir_fd=folder)
        except OSError as error:
            raise RuntimeError(f"Could not remove Rust cache {name}") from error
    return total


def sweep_profile(
    folder: int, cutoff: float, deadline: float, tools: Compilers | None = None
) -> int:
    total = 0
    for path, dirs, files, fd in os.fwalk("incremental", dir_fd=folder):
        if time.monotonic() >= deadline:
            break
        if path == "incremental":
            if tools is not None:
                secrets.SystemRandom().shuffle(dirs)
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
                total += sweep_session(session, cutoff, tools)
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


def checkouts(project: Path) -> Generator[Path]:
    listing = subprocess.check_output(
        ["git", "-C", project, "worktree", "list", "--porcelain", "-z"], timeout=5
    )
    siblings = project.parent / ".worktrees" / project.name
    for entry in listing.split(b"\0"):
        if not entry.startswith(b"worktree "):
            continue
        root = Path(os.fsdecode(entry.removeprefix(b"worktree ")))
        if not (
            root == project
            or root.parent == siblings
            or (
                root.parent == project.parent
                and root.name.startswith(project.name + "-")
            )
        ):
            continue
        if root.resolve() != root or any(
            (root / name).exists() for name in ("rust-toolchain", "rust-toolchain.toml")
        ):
            continue
        cache = root / ".cargo-target"
        if cache.is_dir(follow_symlinks=False):
            yield cache


def metadata_identity(header: bytes) -> bytes:
    start = METADATA_LENGTH_OFFSET + 1
    if not header.startswith(b"rust\0\0\0\x0c") or len(header) < start:
        return b""
    length = header[METADATA_LENGTH_OFFSET]
    compiler = header[start : start + length]
    if len(compiler) != length or not compiler.startswith(b"rustc "):
        return b""
    return compiler.removeprefix(b"rustc ")


def old_metadata(profile: int, tools: Compilers, deadline: float) -> dict[bytes, int]:
    sizes: dict[bytes, int] = {}
    for path, dirs, files, fd in os.fwalk("build", dir_fd=profile):
        if time.monotonic() >= deadline:
            break
        parts = Path(path).parts
        if path == "build":
            secrets.SystemRandom().shuffle(dirs)
        elif len(parts) == PACKAGE:
            dirs[:] = [d for d in dirs if re.fullmatch("[a-f0-9]{16}", d) is not None]
        elif len(parts) == HASH:
            dirs[:] = [d for d in dirs if d == "out"]
        elif len(parts) == OUT:
            dirs.clear()
            for name in files:
                if not name.startswith("lib") or not name.endswith(
                    f"-{parts[2]}.rmeta"
                ):
                    continue
                with suppress(OSError), regular(fd, name) as meta:
                    identity = metadata_identity(os.read(meta, 128))
                    if tools.retired(identity):
                        sizes[identity] = (
                            sizes.get(identity, 0) + os.fstat(meta).st_size
                        )
    return sizes


def report(home: Path, findings: dict[bytes, tuple[int, Path]]) -> None:
    receipt = home / ".local/state/dotfiles-sync/cargo-sweep-reported"
    sent = set(receipt.read_bytes().splitlines()) if receipt.exists() else set()
    new = {v: f for v, f in findings.items() if v not in sent and f[0] >= GIB}
    if len(new) == 0:
        return
    evidence = "\n".join(
        f"{v.decode()}: {size / GIB:.2f} GiB of .rmeta files in {path}"
        for v, (size, path) in new.items()
    )
    print(evidence)
    subprocess.run(
        [
            Path(__file__).resolve().parents[1] / "bin/agent-ledger",
            "feedback",
            "--as",
            "cargo sweep",
            "--project",
            "dotfiles",
            "--fit-summary",
            "--evidence",
            evidence
            + "\nLargest profile per compiler. File sizes include shared blocks. Inspect matching build outputs before cleanup.",
            "Queenspawn library caches remain from retired Rust compilers",
        ],
        check=True,
        timeout=30,
    )
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_bytes(b"\n".join(sorted(sent.union(new))))


def profiles(cache: Path, deadline: float) -> Generator[tuple[Path, list[str], int]]:
    with suppress(OSError):
        for path, dirs, files, fd in os.fwalk(cache):
            if time.monotonic() >= deadline:
                break
            profile = Path(path)
            if profile == cache:
                with regular(fd, "CACHEDIR.TAG") as tag:
                    if not os.read(tag, 80).startswith(
                        b"Signature: 8a477f597d28d172789f06886806bc55"
                    ):
                        break
                secrets.SystemRandom().shuffle(dirs)
                dirs[:] = [
                    d
                    for d in dirs
                    if d in {"debug", "release"}
                    or re.fullmatch(r"[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_-]+", d) is not None
                ]
                continue
            if profile.name not in {"debug", "release"}:
                dirs[:] = [d for d in dirs if d in {"debug", "release"}]
                continue
            dirs.clear()
            yield profile, files, fd


def sweep_projects(project: Path, tools: Compilers) -> int:
    deadline = time.monotonic() + 45
    cutoff = time.time() - 86400
    total = 0
    findings: dict[bytes, tuple[int, Path]] = {}
    caches = list(checkouts(project))
    secrets.SystemRandom().shuffle(caches)
    for cache in caches:
        if time.monotonic() >= deadline:
            break
        for profile, files, fd in profiles(cache, deadline):
            with suppress(OSError):
                if os.fstat(fd).st_mtime < cutoff and built_here(
                    profile,
                    fd,
                    files,
                    cutoff,
                    original=project / ".cargo-target" / profile.relative_to(cache),
                ):
                    with (
                        locked(fd, PROFILE_LOCKS[0]),
                        locked(fd, PROFILE_LOCKS[1]),
                        locked(fd, PROFILE_LOCKS[2]),
                    ):
                        total += sweep_profile(
                            fd, cutoff, min(deadline, time.monotonic() + 0.5), tools
                        )
            with suppress(OSError):
                for version, size in old_metadata(
                    fd, tools, min(deadline, time.monotonic() + 5)
                ).items():
                    if version not in findings or findings[version][0] < size:
                        findings[version] = (size, profile)
    report(project.parent.parent, findings)
    return total


if __name__ == "__main__":
    home = Path.home()
    print(f"Removed {sweep(home / '.local/state')} bytes of incremental Rust caches")
    project = home / "Code/QueenspawnGames"
    if (project / ".git").is_dir():
        tools = compilers(home)
        if tools is None:
            print(
                "Skipping Queenspawn because the installed Rust compilers could not be identified"
            )
        else:
            print(
                f"Removed {sweep_projects(project, tools)} bytes of retired compiler caches"
            )
