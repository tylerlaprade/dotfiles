#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple, cast

CHUNK_SIZE = 1 << 20
SHA256 = re.compile(r"[0-9a-f]{64}")


class VerificationError(ValueError):
    pass


class File(NamedTuple):
    size: int
    sha256: str


type Inventory = dict[str, File | None]


class Options(argparse.Namespace):
    repository: str
    tag: str
    legacy_root: Path
    baseline_jsonl: Path
    scratchdir: Path
    verify_others: bool


def relative_name(value: object) -> str:
    if (
        not isinstance(value, str)
        or "\0" in value
        or (value != "." and not {"", ".", ".."}.isdisjoint(value.split("/")))
    ):
        raise VerificationError("invalid relative path")
    return value


def load_baseline(path: Path) -> Inventory:
    entries: Inventory = {}
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, 1):
            row: object = json.loads(line)
            if not isinstance(row, dict):
                raise VerificationError(f"invalid baseline row {number}")
            row = cast("dict[str, object]", row)
            name = relative_name(row.get("path"))
            kind, size, digest = row.get("type"), row.get("size"), row.get("sha256")
            if name in entries:
                raise VerificationError(f"duplicate baseline path {name!r}")
            if kind == "dir":
                entries[name] = None
            elif (
                kind == "file"
                and name != "."
                and type(size) is int
                and size >= 0
                and isinstance(digest, str)
                and SHA256.fullmatch(digest) is not None
            ):
                entries[name] = File(size, digest)
            else:
                raise VerificationError(f"invalid baseline row {number}")
    if len(entries) == 0:
        raise VerificationError("empty baseline")
    entries.pop(".", None)
    return entries


def take(entries: Inventory, name: str, origin: str) -> File | None:
    if name not in entries:
        raise VerificationError(f"{origin} has unexpected or duplicate path {name!r}")
    return entries.pop(name)


def require_complete(entries: Inventory, origin: str) -> None:
    if len(entries) != 0:
        raise VerificationError(f"{origin} is missing {next(iter(entries))!r}")


def check_file(path: Path, expected: File, name: str, origin: str) -> None:
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or expected.size != info.st_size
            or expected.sha256 != hashlib.file_digest(stream, "sha256").hexdigest()
        ):
            raise VerificationError(f"{origin} file differs from baseline at {name!r}")


def walk_error(error: OSError) -> None:
    raise error


def verify_raw(root: Path, inventory: Inventory) -> None:
    remaining = inventory.copy()
    for parent, dirs, files in root.walk(on_error=walk_error):
        for name in dirs:
            relative = (parent / name).relative_to(root).as_posix()
            if take(remaining, relative, "raw backup") is not None:
                raise VerificationError(f"raw backup has a directory at {relative!r}")
        for name in files:
            path = parent / name
            relative = path.relative_to(root).as_posix()
            expected = take(remaining, relative, "raw backup")
            if expected is None or not stat.S_ISREG(path.lstat().st_mode):
                raise VerificationError(
                    f"raw backup expected a regular file at {relative!r}"
                )
            check_file(path, expected, relative, "raw backup")
    require_complete(remaining, "raw backup")


def snapshot_id(restic: list[str], tag: str, root: Path) -> str:
    result = subprocess.run(
        [*restic, "snapshots", "--json", "--tag", tag],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    snapshots: object = json.loads(result.stdout)
    if not isinstance(snapshots, list):
        raise VerificationError("invalid restic snapshot list")
    snapshots = cast("list[object]", snapshots)
    if len(snapshots) != 1:
        raise VerificationError(f"expected exactly one snapshot tagged {tag!r}")
    snapshot: object = snapshots[0]
    if not isinstance(snapshot, dict):
        raise VerificationError("invalid restic snapshot metadata")
    snapshot = cast("dict[str, object]", snapshot)
    identifier = snapshot.get("id")
    if (
        not isinstance(identifier, str)
        or SHA256.fullmatch(identifier) is None
        or snapshot.get("paths") != [str(root)]
    ):
        raise VerificationError("legacy snapshot does not match the requested root")
    return identifier


def verify_dump(
    restic: list[str], identifier: str, root: Path, inventory: Inventory, scratch: Path
) -> None:
    remaining = inventory.copy()
    with (
        TemporaryDirectory(dir=scratch, prefix="verify-history-") as work,
        subprocess.Popen(
            [*restic, "dump", "--archive", "tar", f"{identifier}:{root}", "/"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as process,
    ):
        stream = process.stdout
        if stream is None:
            raise VerificationError("restic dump has no output stream")
        target = Path(work) / "restored"
        try:
            with tarfile.open(fileobj=stream, mode="r|") as archive:
                for member in archive:
                    name = relative_name(member.name)
                    if name == "." and member.isdir():
                        continue
                    expected = take(remaining, name, "restored backup")
                    if expected is None and member.isdir():
                        continue
                    if (
                        expected is None
                        or not member.isfile()
                        or member.size != expected.size
                    ):
                        raise VerificationError(
                            f"restored backup has wrong type or size at {name!r}"
                        )
                    source = archive.extractfile(member)
                    if source is None:
                        raise VerificationError(f"cannot restore {name!r}")
                    with source, target.open("xb") as restored:
                        shutil.copyfileobj(source, restored, CHUNK_SIZE)
                    check_file(target, expected, name, "restored backup")
                    target.unlink()
            while stream.read(CHUNK_SIZE) != b"":
                pass
            if (status := process.wait()) != 0:
                raise VerificationError(f"restic dump exited with status {status}")
        finally:
            stream.close()
            if process.poll() is None:
                process.kill()
    require_complete(remaining, "restored backup")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify a restic recovery against a frozen baseline."
    )
    parser.add_argument("repository")
    parser.add_argument("tag", choices=("legacy-pro", "legacy-air"))
    parser.add_argument("legacy_root", type=Path)
    parser.add_argument("baseline_jsonl", type=Path)
    parser.add_argument("scratchdir", type=Path)
    parser.add_argument("--verify-others", action="store_true")
    args = parser.parse_args(namespace=Options())
    try:
        if os.environ.get("RESTIC_PASSWORD_COMMAND", "") == "":
            raise VerificationError("RESTIC_PASSWORD_COMMAND is required")
        raw = args.legacy_root.expanduser()
        if raw.is_symlink() or not raw.is_dir():
            raise VerificationError("legacy root must be a directory")
        root = raw.resolve(strict=True)
        scratch = args.scratchdir.expanduser().resolve(strict=True)
        if not scratch.is_dir() or scratch.is_relative_to(root):
            raise VerificationError(
                "scratchdir must be a directory outside the legacy root"
            )
        restic = ["restic", "--no-cache", "--repo", args.repository]
        inventory = load_baseline(args.baseline_jsonl.expanduser())
        identifier = snapshot_id(restic, args.tag, root)
        verify_raw(root, inventory)
        verify_dump(restic, identifier, root, inventory, scratch)
        if args.verify_others:
            subprocess.run(
                [*restic, "check", "--read-data"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
    except subprocess.CalledProcessError as error:
        print(f"restic exited with status {error.returncode}", file=sys.stderr)
        return 1
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f"history verification failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Verified {args.tag} snapshot {identifier} against the raw backup and {len(inventory)} baseline paths."
    )
    if args.verify_others:
        print("Verified all repository data with restic check --read-data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
