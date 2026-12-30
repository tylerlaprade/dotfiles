#!/opt/homebrew/bin/python3 -I
from __future__ import annotations

import fcntl
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parent))

from history_sources import sources

STATE = Path.home() / ".local/state/history-restic"
REPOSITORY = STATE / "history"
KEYCHAIN_COMMAND = "/usr/bin/security find-generic-password -a tyler -s com.tylerlaprade.agent-history.restic -w"
SSH = [
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "StrictHostKeyChecking=yes",
]
WEEK = 7 * 86400
CLOUD = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Agent History"
PUBLISHER = Path.home() / ".local/share/agents/current/lib/restic_mirror.py"
RECEIPTS = STATE / "icloud"


class Snapshot(TypedDict):
    id: str
    tags: list[str]
    time: str


def write_receipt(path: Path, data: object) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(json.dumps(data).encode())
        out.flush()
        os.fsync(out.fileno())
    Path(out.name).replace(path)


def run(*args: str) -> bytes:
    return subprocess.check_output(
        args,
        env={
            **os.environ,
            "GOMAXPROCS": "2",
            "RESTIC_PASSWORD_COMMAND": KEYCHAIN_COMMAND,
        },
    )


def backup(repo: str, home: Path, tag: str, *options: str) -> None:
    attempt = str(time.time_ns())
    (STATE / f"{tag}-attempt").write_text(attempt)
    with (
        tempfile.TemporaryDirectory(dir=STATE) as work,
        sources(home, Path(work)) as paths,
    ):
        if len(paths) == 0:
            raise ValueError(f"No history at {home}")
        result = run(
            "restic",
            "--no-cache",
            "-r",
            repo,
            *options,
            "backup",
            "--json",
            "--compression",
            "auto",
            "--read-concurrency",
            "1",
            "--group-by",
            "host,tags",
            "--tag",
            tag,
            *map(str, paths),
        )

        summary: dict[str, str] = json.loads(result.splitlines()[-1])
        if summary["message_type"] != "summary":
            raise ValueError("Missing restic snapshot summary")
        write_receipt(
            STATE / f"{tag}-completed.json",
            {
                "attempt": attempt,
                "id": summary["snapshot_id"],
                "completed": datetime.now(UTC).isoformat(),
            },
        )


def personal(host: str) -> None:
    last = STATE / "last-success"
    for attempt in range(2):
        if subprocess.run(["ssh", *SSH, host, "true"], check=False).returncode != 0:
            if last.exists() and time.time() - last.stat().st_mtime < WEEK:
                print(f"{host} unavailable, waiting for the next daily backup")
                return
            raise SystemExit("Other Mac unreachable and history backup overdue")
        try:
            backup(
                f"sftp:{host}:{REPOSITORY}",
                Path.home(),
                "air",
                "-o",
                f"sftp.args={shlex.join(SSH)}",
            )
        except subprocess.CalledProcessError:
            if attempt == 1:
                raise
        else:
            last.touch()
            break


def newest_snapshots(posted: set[str]) -> dict[str, str]:
    snapshots: list[Snapshot] = json.loads(
        run("restic", "--no-cache", "-r", str(REPOSITORY), "snapshots", "--json")
    )
    times: dict[str, str] = {}
    for snapshot in snapshots:
        if snapshot["id"] in posted:
            for host in ("pro", "air"):
                if host in snapshot.get("tags", []):
                    times[host] = max(times.get(host, ""), snapshot["time"])
    return times


def cloud_paths() -> list[Path]:
    staged: dict[str, list[str]] = json.loads(
        (RECEIPTS / "published.json").read_bytes()
    )
    files = staged["objects"]
    if "config" not in files or not any(
        name.startswith("snapshots/") for name in files
    ):
        raise ValueError("Incomplete iCloud repository")
    paths = [CLOUD / name for name in files]
    if any(
        not path.is_file() or not path.resolve().is_relative_to(CLOUD) for path in paths
    ):
        raise ValueError("Missing iCloud object")
    return paths


def confirm_delivery() -> None:
    paths = cloud_paths()
    posted = {path.name for path in paths if path.parent == CLOUD / "snapshots"}
    times = newest_snapshots(posted)
    write_receipt(
        RECEIPTS / "uploaded.json",
        {
            "verified": datetime.now(UTC).isoformat(),
            "snapshots": sorted(posted),
            "newest": times,
        },
    )
    if not (STATE / "pro-completed.json").is_file():
        raise ValueError(
            "Uploaded available snapshots but the Pro backup has not completed"
        )
    latest: dict[str, str] = json.loads((STATE / "pro-completed.json").read_bytes())
    if (
        latest["id"] not in posted
        or latest["attempt"] != (STATE / "pro-attempt").read_text()
    ):
        raise ValueError("Uploaded available snapshots without the latest Pro backup")
    for host in ("pro", "air"):
        if (
            host not in times
            or datetime.fromisoformat(times[host]).timestamp() < time.time() - WEEK
        ):
            raise ValueError(f"iCloud has no recent {host} backup")


def publish() -> None:
    if not CLOUD.parent.is_dir():
        raise ValueError("iCloud Drive is unavailable")
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-I", str(PUBLISHER)]
    paths = [str(REPOSITORY), str(CLOUD), str(RECEIPTS)]
    run(*command, "publish", *paths)
    confirm_delivery()
    history = RECEIPTS / "monthly-size.json"
    sizes: dict[str, object] = (
        json.loads(history.read_bytes()) if history.is_file() else {}
    )
    if datetime.now(UTC).strftime("%Y-%m") not in sizes:
        run(*command, "verify", *paths)


def main() -> None:
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "operation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        match sys.argv[1:]:
            case ["agent"]:
                backup(str(REPOSITORY), Path.home(), "pro")
            case ["publish"]:
                publish()
            case ["personal", host]:
                personal(host)
            case _:
                raise SystemExit("Expected agent, personal HOST or publish")


if __name__ == "__main__":
    main()
