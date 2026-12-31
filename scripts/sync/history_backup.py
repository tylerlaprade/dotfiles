#!/opt/homebrew/bin/python3 -I
from __future__ import annotations

import ctypes
import fcntl
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / ".agents/skills/recall/scripts")
)

import hosts

FOLDERS = (
    ".claude/projects",
    ".codex/sessions",
    ".codex/archived_sessions",
    ".grok/sessions",
    ".local/share/recall/gone",
    ".local/share/muse/sessions",
    ".gemini/antigravity-cli/brain/*/.system_generated/logs",
)
STATE = Path.home() / ".local/state/history-restic"
REPO = STATE / "history"
CLOUD = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Agent History"
SSH = ["-oBatchMode=yes", "-oConnectTimeout=10", "-oStrictHostKeyChecking=yes"]
FORWARD_SECONDS = 20
RESTIC = ["restic", "--no-cache", "--retry-lock=10m"]
COPY = ["rsync", "--mkpath", "--ignore-existing", "--bwlimit=1024", "--files-from=-"]
RESERVE = 200_000_000_000
MATERIALIZE_DATALESS_FILES = 3
PROCESS_SCOPE = 0
ENABLE = 2
KEYCHAIN = "/usr/bin/security find-generic-password -a tyler -s com.tylerlaprade.agent-history.restic -w"
EVICT = """
ObjC.import("Foundation");
function run([path]) {
    const url = $.NSURL.fileURLWithPath(path), error = Ref();
    if (!$.NSFileManager.defaultManager.evictUbiquitousItemAtURLError(url, error))
        throw Error(ObjC.unwrap(error[0].localizedDescription));
}
"""
UPLOADED = """
ObjC.import("Foundation");
function run(paths) {
    for (const path of paths) {
        const url = $.NSURL.fileURLWithPath(path), value = Ref();
        if (!url.getResourceValueForKeyError(value, $.NSURLUbiquitousItemIsUploadedKey, Ref())
            || ObjC.unwrap(value[0]) !== true) throw Error("iCloud upload pending");
    }
}
"""


def sources(home: Path, work: Path) -> list[Path]:
    paths = [p for pattern in FOLDERS for p in home.glob(pattern) if p.is_dir()]
    if any(path.resolve() != path for path in paths):
        raise ValueError("Missing history or linked transcript")
    db = home / ".local/share/opencode/opencode.db"
    if db.is_file():
        snapshot = work / db.name
        with (
            closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(snapshot)) as target,
        ):
            source.backup(target)
        paths.append(snapshot)
    if len(paths) == 0:
        raise ValueError("No history")
    return paths


def stamp(tag: str, snapshot: str) -> None:
    if re.fullmatch("[0-9a-f]{64}", snapshot) is None:
        raise ValueError("Invalid snapshot ID")
    with tempfile.NamedTemporaryFile(dir=STATE, delete=False) as marker:
        marker.write(snapshot.encode())
    Path(marker.name).replace(STATE / tag)


def backup(tag: str, host: str = "", ssh: list[str] = SSH) -> str:
    repo = f"sftp:{host}:{REPO}" if host != "" else str(REPO)
    command = [*RESTIC, "-r", repo, "-o", f"sftp.args={shlex.join(ssh)}", "backup"]
    flags = ["--read-concurrency=1", "--group-by=host,tags", "--files-from-raw=-"]
    with tempfile.TemporaryDirectory(dir=STATE) as work:
        paths = sources(Path.home(), Path(work))
        data = b"".join(os.fsencode(path) + b"\0" for path in paths)
        result = subprocess.check_output(
            [*command, *flags, "--quiet", "--json", "--tag", tag], input=data
        )
    snapshot: str = json.loads(result)["snapshot_id"]
    stamp(tag, snapshot)
    return snapshot


def answers(host: str, ssh: list[str]) -> bool:
    return subprocess.call(["ssh", *ssh, host, "true"]) == 0


@contextmanager
def rex_forward(label: str, host: str) -> Generator[list[str]]:
    path = STATE / "ssh.sock"
    path.unlink(missing_ok=True)
    command = [hosts.rex_binary(), "-S", label, "--autostart=false", "forward", "new"]
    forward = subprocess.Popen(
        [*command, "-s", "Workers", "-L", f"{path}:localhost:22"]
    )
    try:
        deadline = time.monotonic() + FORWARD_SECONDS
        while (
            not path.is_socket()
            and forward.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.1)
        proxy = f"-oProxyCommand=/usr/bin/nc -U {shlex.quote(str(path))}"
        yield [*SSH, f"-oHostKeyAlias={host.lower()}", proxy]
    finally:
        forward.terminate()
        try:
            forward.wait(FORWARD_SECONDS)
        except subprocess.TimeoutExpired:
            forward.kill()
            forward.wait()


@contextmanager
def route(host: str) -> Generator[list[str]]:
    if answers(host, SSH):
        yield SSH
        return
    (STATE / "missed").touch()
    for label in hosts.hosts_called(host.removesuffix(".local"), local=True):
        with rex_forward(label, host) as ssh:
            if answers(host, ssh):
                yield ssh
                return
    raise SystemExit("Air backup overdue, Pro unreachable")


def personal(host: str) -> None:
    for attempt in range(2):
        with route(host) as ssh:
            try:
                snapshot = backup("air", host, ssh)
            except subprocess.CalledProcessError:
                if attempt == 1:
                    raise
            else:
                (STATE / "missed").unlink(missing_ok=True)
                remote = ".local/share/dotfiles/current/scripts/sync/history_backup.py"
                subprocess.check_call(["ssh", *ssh, host, remote, "receive", snapshot])
                return


def retry(host: str) -> None:
    missed = STATE / "missed"
    if not missed.exists():
        return
    try:
        personal(host)
    finally:
        missed.unlink(missing_ok=True)


def quota() -> int:
    value = subprocess.check_output(["brctl", "quota"], text=True, timeout=30)
    match = re.match(r"^(\d+) bytes of quota remaining\b", value)
    if match is None:
        raise ValueError("Cannot read iCloud quota")
    return int(match[1])


def confirm(files: list[Path]) -> None:
    for n in range(0, len(files), 100):
        paths = [str(CLOUD / p) for p in files[n : n + 100]]
        cmd = ["osascript", "-l", "JavaScript", "-e", UPLOADED, *paths]
        for _ in range(60):
            if subprocess.call(cmd, stderr=subprocess.DEVNULL, timeout=60) == 0:
                break
            time.sleep(10)
        else:
            raise TimeoutError("Unconfirmed iCloud history upload")


def enable_downloads() -> None:
    policy = ctypes.CDLL(None, use_errno=True).setiopolicy_np
    if policy(MATERIALIZE_DATALESS_FILES, PROCESS_SCOPE, ENABLE) != 0:
        raise OSError(ctypes.get_errno(), "Cannot fetch iCloud placeholders on demand")


def receive(snapshot: str) -> None:
    if not (REPO / "snapshots" / snapshot).is_file():
        raise ValueError("Air snapshot missing")
    stamp("air", snapshot)
    rex = subprocess.check_output(
        [Path.home() / ".local/bin/rex-path"], text=True
    ).strip()
    args = [
        "run",
        "-s",
        "Workers",
        "--focus=false",
        "--wait",
        "--label",
        "History",
        "--",
    ]
    subprocess.check_call(
        [rex, *args, str(Path(__file__).resolve()), "publish", snapshot]
    )


def publish(trigger: str = "") -> None:
    with (STATE / "publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = STATE / "published"
        if (
            trigger != ""
            and receipt.exists()
            and trigger in receipt.read_text().split()
        ):
            return
        publish_locked()


def publish_locked() -> None:
    if not CLOUD.parent.is_dir():
        raise ValueError("iCloud Drive unavailable")
    subprocess.check_call([*RESTIC, "-r", str(REPO), "check", "--quiet"])
    groups = []
    valid = re.compile("config|[a-f0-9]{64}").fullmatch
    for pattern in ("snapshots/*", "index/*", "data/??/*", "keys/*", "config"):
        paths = REPO.glob(pattern)
        groups.append([p.relative_to(REPO) for p in paths if valid(p.name) is not None])
    if not all(groups):
        raise ValueError("Incomplete restic repository")
    remaining = quota()
    for files in reversed(groups):
        size = sum((REPO / p).stat().st_size for p in files if not (CLOUD / p).exists())
        remaining = min(remaining, quota()) - size
        if remaining < RESERVE:
            raise SystemExit("History upload would leave less than 200 GB for photos")
        cmd = [*COPY, f"--temp-dir={STATE}", f"{REPO}/", f"{CLOUD}/"]
        subprocess.run(
            cmd, input="".join(f"{p}\n" for p in files), text=True, check=True
        )
        confirm(files)
    with tempfile.NamedTemporaryFile(dir=STATE, delete=False) as receipt:
        receipt.write(" ".join(p.name for p in groups[0]).encode())
    Path(receipt.name).replace(STATE / "published")
    month = time.strftime("%Y-%m")
    log = STATE / "monthly.tsv"
    rows = log.read_text().splitlines() if log.exists() else []
    if len(rows) == 0 or rows[-1].split()[0] != month:
        enable_downloads()
        cmd = [*RESTIC, "--no-lock", "-r", str(CLOUD), "check", "--read-data-subset=5%"]
        subprocess.check_call(cmd)
        size = sum((CLOUD / p).stat().st_size for group in groups for p in group)
        growth = size - int(rows[-1].split()[1]) if len(rows) > 0 else "-"
        with log.open("a") as out:
            print(month, size, growth, sep="\t", file=out)

    evict(groups)


def evict(groups: list[list[Path]]) -> None:
    subprocess.check_call(["osascript", "-l", "JavaScript", "-e", EVICT, str(CLOUD)])
    if any((CLOUD / p).stat().st_blocks for group in groups for p in group):
        raise OSError("Some iCloud backup objects are still downloaded")


if __name__ == "__main__":
    os.umask(0o077)
    os.environ["GOMAXPROCS"] = "2"
    os.environ["RESTIC_PASSWORD_COMMAND"] = KEYCHAIN
    STATE.mkdir(parents=True, exist_ok=True)
    match sys.argv[1:]:
        case ["agent"]:
            backup("pro")
        case ["personal", host]:
            personal(host)
        case ["retry", host]:
            retry(host)
        case ["receive", snapshot]:
            receive(snapshot)
        case ["publish", *ids] if len(ids) <= 1:
            publish(*ids)
        case _:
            raise SystemExit("Expected agent, personal HOST, retry HOST or publish")
