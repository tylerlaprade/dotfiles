#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import TypedDict, cast

import threeway


class Record(TypedDict):
    kind: str
    target: str
    key: str
    before: bytes
    after: bytes | None


def read(path: Path) -> Record:
    if (
        path.is_symlink()
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o077 != 0
    ):
        sys.exit("Unsafe undo record")
    return cast("Record", plistlib.loads(path.read_bytes(), fmt=plistlib.FMT_BINARY))


def restore(path: Path) -> None:
    record = read(path)
    match record["kind"]:
        case "file":
            target = Path(record["target"])
            before = record.get("before")
            threeway.replace_file(target, record["after"], before, int(record["key"]))
            if threeway.contents(target) != before:
                sys.exit("Settings undo did not land")
            return
        case "codex":
            script = "sync-codex-settings.py"
        case "hex" | "hex-vocabulary":
            script = "sync-hex.py"
        case "power":
            script = "sync-power.py"
        case "macos-defaults" | "dock" | "login-items" | "night-shift" | "default-apps":
            script = "sync-macos-defaults.py"
        case _:
            sys.exit("Unrecognized undo record")
    sys.exit(
        subprocess.run(
            [str(Path(__file__).with_name(script)), "--undo", str(path)], check=False
        ).returncode
    )


class Options(argparse.Namespace):
    record: str | None = None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List settings backups, or restore one by its ID unless it has changed since."
    )
    parser.add_argument("record", nargs="?")
    options = parser.parse_args(namespace=Options())
    directory = threeway.BASE_DIR / "undo"
    if directory.is_symlink():
        sys.exit("Unsafe undo directory")
    for path in sorted(directory.glob("*.plist"), reverse=True):
        if options.record is None:
            record = read(path)
            label = (
                Path(record["target"]).name
                if record["kind"] == "file"
                else record["kind"]
            )
            print(path.stem, label)
        elif options.record == path.stem:
            restore(path)
            return
    if options.record is not None:
        sys.exit("No such settings backup")


if __name__ == "__main__":
    main()
