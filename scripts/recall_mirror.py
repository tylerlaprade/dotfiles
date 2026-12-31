#!/opt/homebrew/bin/python3
"""Keep a copy of each other Mac's session transcripts in ~/.local/state/recall/hosts/<host>/, so recall searches
them whether or not that Mac is awake.

Each run asks a reachable Rex host for its list of session files, with size and mtime, copies the files whose size
or mtime differ from what the last run recorded, and records them. Nothing at the source is changed, and a file
deleted at the source stays in the copy.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import NamedTuple, cast

import recall_manifest as manifest
from hosts import (
    HostError,
    first_session,
    hosts_named,
    is_windows,
    objects,
    parse_object,
    rex,
    run_in_block,
)
from recall_manifest import MIRROR_DIR, RECORD_DIR, STATE_DIR, Entry

REMOTE_PYTHON = "/opt/homebrew/bin/python3"
COPY_BATCH = 100
LOCK_PATH = STATE_DIR / "mirror.lock"

type Record = dict[str, tuple[int, int]]


class UnreachableError(HostError):
    pass


class Outcome(NamedTuple):
    host: str
    copied: int
    megabytes: float
    note: str


def remote_command() -> list[str]:
    return [
        REMOTE_PYTHON,
        "-c",
        Path(manifest.__file__).read_text(encoding="utf-8") + "\nwrite_export()\n",
    ]


def safe_relative(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or path.parts == ():
        raise HostError(f"unsafe path in the manifest: {name}")
    return path


def entries_from(text: str, host: str) -> tuple[str, list[Entry]]:
    fields = parse_object(text, f"the manifest from {host}")
    hostname = fields.get("hostname")
    if not isinstance(hostname, str):
        raise HostError(f"the manifest from {host} names no hostname")
    entries: list[Entry] = []
    for row in objects(fields.get("entries")):
        destination, source = row.get("destination"), row.get("source")
        size, mtime_ns = row.get("size"), row.get("mtime_ns")
        if not (
            isinstance(destination, str)
            and isinstance(source, str)
            and isinstance(size, int)
            and isinstance(mtime_ns, int)
        ):
            raise HostError(f"the manifest from {host} has a malformed entry")
        safe_relative(destination)
        safe_relative(source)
        entries.append(Entry(destination, source, size, mtime_ns))
    return hostname, entries


def load_record(host: str) -> Record:
    path = RECORD_DIR / f"{host}.json"
    if not path.is_file():
        return {}
    stored = cast("dict[str, list[int]]", json.loads(path.read_text(encoding="utf-8")))
    return {name: (values[0], values[1]) for name, values in stored.items()}


def save_record(host: str, record: Record) -> None:
    RECORD_DIR.mkdir(parents=True, exist_ok=True)
    path = RECORD_DIR / f"{host}.json"
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(record), encoding="utf-8")
    partial.replace(path)


def fetch_manifest(host: str, session: str) -> tuple[str, list[Entry]]:
    ran = run_in_block(host, session, remote_command(), windows=False)
    if ran.exit_code != 0:
        raise HostError(
            f"listing the session files on {host} failed: {ran.shown.strip()}"
        )
    with tempfile.TemporaryDirectory() as scratch:
        target = Path(scratch) / manifest.MANIFEST_NAME
        remote = manifest.EXPORT_DIR_RELATIVE / manifest.MANIFEST_NAME
        rex(host, "cp", f":{remote.as_posix()}", str(target))
        return entries_from(target.read_text(encoding="utf-8"), host)


def copy_group(host: str, directory: str, group: list[Entry]) -> None:
    target = MIRROR_DIR / host / directory
    target.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(group), COPY_BATCH):
        batch = group[start : start + COPY_BATCH]
        for entry in batch:
            keep_replaced(local_copy(host, entry), entry.size)
        rex(host, "cp", *[f":{entry.source}" for entry in batch], f"{target}/")


def local_copy(host: str, entry: Entry) -> Path:
    return MIRROR_DIR / host / entry.destination


def keep_replaced(copy: Path, size: int) -> None:
    """Keep beside it, under a name no search reads, a transcript's copy that a rewritten source is about to replace."""
    if copy.suffix != ".jsonl" or not copy.is_file():
        return
    held = copy.stat()
    if held.st_size != size:
        kept = copy.with_name(f"{copy.name}.replaced-{held.st_mtime_ns}")
        shutil.copy2(copy, kept)


def appendable(host: str, entry: Entry) -> bool:
    copy = local_copy(host, entry)
    return (
        entry.destination != manifest.OPENCODE_DB_RELATIVE.as_posix()
        and copy.is_file()
        and 0 < copy.stat().st_size < entry.size
    )


def fetch_appended(
    host: str, session: str, entries: list[Entry]
) -> tuple[list[Entry], list[Entry], int]:
    """Append to each local copy the bytes past its end, when the copy still matches the source's start.

    Returns the entries appended to, the ones whose copy no longer matches, and the bytes appended.
    """
    requests = []
    for number, entry in enumerate(entries):
        copy = local_copy(host, entry)
        offset = copy.stat().st_size
        requests.append(
            {
                "id": number,
                "source": entry.source,
                "offset": offset,
                "sha256": manifest.prefix_digest(copy, offset),
            }
        )
    export = manifest.EXPORT_DIR_RELATIVE.as_posix()
    with tempfile.TemporaryDirectory() as scratch:
        sent = Path(scratch) / manifest.REQUESTS_NAME
        sent.write_text(json.dumps(requests), encoding="utf-8")
        rex(host, "cp", str(sent), f":{export}/{manifest.REQUESTS_NAME}")
        source = (
            Path(manifest.__file__).read_text(encoding="utf-8") + "\nwrite_parts()\n"
        )
        ran = run_in_block(host, session, [REMOTE_PYTHON, "-c", source], windows=False)
        if ran.exit_code != 0:
            raise HostError(
                f"fetching the new bytes on {host} failed: {ran.shown.strip()}"
            )
        rex(
            host,
            "cp",
            f":{export}/{manifest.RESULTS_NAME}",
            str(Path(scratch) / manifest.RESULTS_NAME),
        )
        results = parse_object(
            (Path(scratch) / manifest.RESULTS_NAME).read_text(encoding="utf-8"),
            "the results",
        )
        matched = [
            entry
            for number, entry in enumerate(entries)
            if results.get(str(number)) is True
        ]
        parts = Path(scratch) / manifest.PARTS_NAME
        if matched != []:
            parts.mkdir()
            rex(host, "cp", f":{export}/{manifest.PARTS_NAME}/*", f"{parts}/")
        added = 0
        for number, entry in enumerate(entries):
            if results.get(str(number)) is not True:
                continue
            piece = (parts / str(number)).read_bytes()
            copy = local_copy(host, entry)
            with copy.open("ab") as handle:
                _ = handle.write(piece)
            os.utime(copy, ns=(entry.mtime_ns, entry.mtime_ns))
            added += len(piece)
    return matched, [entry for entry in entries if entry not in matched], added


def transfer(
    host: str, session: str, whole: list[Entry], growing: list[Entry], record: Record
) -> tuple[int, int]:
    copied = 0
    size = 0
    failures: list[str] = []
    try:
        if growing != []:
            appended, mismatched, added = fetch_appended(host, session, growing)
            for entry in appended:
                record[entry.destination] = (entry.size, entry.mtime_ns)
            copied += len(appended)
            size += added
            whole = [*whole, *mismatched]
        groups: dict[str, list[Entry]] = {}
        for entry in whole:
            groups.setdefault(
                PurePosixPath(entry.destination).parent.as_posix(), []
            ).append(entry)
        for directory, group in groups.items():
            try:
                copy_group(host, directory, group)
            except HostError as error:
                failures.append(str(error))
                continue
            for entry in group:
                record[entry.destination] = (entry.size, entry.mtime_ns)
            copied += len(group)
            size += sum(entry.size for entry in group)
    finally:
        save_record(host, record)
    if failures != []:
        raise HostError(
            f"{len(failures)} folders did not copy, the first: {failures[0]}"
        )
    return copied, size


def mirror_host(host: str) -> Outcome:
    try:
        session = first_session(host)
    except HostError as error:
        raise UnreachableError(str(error)) from error
    if is_windows(host):
        return Outcome(host, 0, 0, "skipped: Windows keeps no transcripts here")
    hostname, entries = fetch_manifest(host, session)
    if hostname == socket.gethostname():
        return Outcome(host, 0, 0, "skipped: this Mac")
    record = load_record(host)
    wanted = manifest.stale(entries, record)
    growing = [entry for entry in wanted if appendable(host, entry)]
    whole = [entry for entry in wanted if entry not in growing]
    to_copy = sum(entry.size for entry in whole) + sum(
        entry.size - local_copy(host, entry).stat().st_size for entry in growing
    )
    if wanted != []:
        print(
            f"{host}: will copy {len(wanted)} files, {to_copy / 1e6:.1f} MB", flush=True
        )
    copied, size = transfer(host, session, whole, growing, record)
    return Outcome(host, copied, size / 1e6, "")


class Arguments(argparse.Namespace):
    host: list[str] | None


def parse_arguments() -> Arguments:
    parser = argparse.ArgumentParser(
        description="Copy other Macs' session transcripts for recall"
    )
    parser.add_argument(
        "--host",
        action="append",
        metavar="HOST",
        help="a Rex host to copy; default: every Rex host",
    )
    return parser.parse_args(namespace=Arguments())


def main() -> None:
    args = parse_arguments()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("mirror: another run is copying", file=sys.stderr)
            return
        failed = False
        for host in hosts_named(["all"] if args.host is None else args.host):
            try:
                outcome = mirror_host(host)
            except UnreachableError as error:
                print(f"{host}: not reached: {error}", file=sys.stderr)
                continue
            except HostError as error:
                print(f"{host}: {error}", file=sys.stderr)
                failed = True
                continue
            detail = (
                outcome.note
                if outcome.note != ""
                else f"copied {outcome.copied} files, {outcome.megabytes:.1f} MB"
            )
            print(f"{outcome.host}: {detail}")
        if failed:
            sys.exit(1)


if __name__ == "__main__":
    main()
