#!/opt/homebrew/bin/python3
"""Usage: share-file PATH... WHO

Puts each PATH where WHO can open it and prints what to say about it. WHO is `tyler`, or the name or id of another
session. A folder travels as one zip.

  share-file report.pdf tyler    iCloud Drive > From agents, which both Macs and his phone sync. Nothing opens or
                                 sounds; Tyler finds it when he looks. It prints the words to tell him.
  share-file report.pdf builder  Prints the file's full path for the session named builder. On that session's own
                                 Mac nothing is copied. On the other Mac the file is copied into
                                 ~/.local/state/share-file/inbox and the path printed is that Mac's.

Sharing the same file again updates it in place. A different file with the same name never replaces it: it is saved
as "name 2.ext" and the output says so. A file Tyler changed is never overwritten either. Agents never delete from
From agents; Tyler deletes what he is done with, and one delete there reaches every device. Copies in an inbox are
removed 14 days after they arrive.

Exit status: 0 the file is there. 1 it did not go. 2 bad usage. 3 it is saved and will arrive by itself, because the
other Mac did not answer or iCloud has not delivered it yet; do not tell Tyler it is there.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

if TYPE_CHECKING:
    from collections.abc import Generator

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hosts
import mac_in_use

PYTHON = "/opt/homebrew/bin/python3"
ICLOUD_RELATIVE = "Library/Mobile Documents/com~apple~CloudDocs"
ICLOUD_DRIVE = Path.home() / ICLOUD_RELATIVE
SHARED_FOLDER = "From agents"
STATE = Path.home() / ".local/state/share-file"
INBOX = ".local/state/share-file/inbox"
SESSION_TAB = Path.home() / ".local/share/agents/current/bossman/bin/session-tab"
TYLER = "tyler"
KEEP_DAYS = 14
ARRIVAL_SECONDS = 45
ORIGIN_DIGITS = 10
FAILED = 1
USAGE = 2
LATER = 3
MINIMUM_ARGUMENTS = 2

PREPARE_INBOX = f"""
import sys
import time
from pathlib import Path

inbox = Path.home() / {INBOX!r}
cutoff = time.time() - float(sys.argv[2]) * 86400
if inbox.is_dir():
    for copy in inbox.rglob("*"):
        if copy.is_file() and copy.stat().st_ctime < cutoff:
            copy.unlink()
    for folder in inbox.iterdir():
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
(inbox / sys.argv[1]).mkdir(parents=True, exist_ok=True)
print(Path.home())
"""

DOWNLOAD = """
ObjC.import("Foundation");
function run(argv) {
    const url = $.NSURL.fileURLWithPath(argv[0]);
    const error = Ref();
    if (!$.NSFileManager.defaultManager.startDownloadingUbiquitousItemAtURLError(url, error))
        throw new Error(ObjC.unwrap(error[0].localizedDescription));
}
"""

CHECK_ARRIVAL = f"""
import hashlib
import signal
import stat
import subprocess
import sys
import time
from itertools import batched
from pathlib import Path

folder = Path.home() / {ICLOUD_RELATIVE!r} / {SHARED_FOLDER!r}
requested = set()
checked = {{}}

def timed_out(*_):
    print("missing")
    sys.exit(0)

def version(found):
    return found.st_dev, found.st_ino, found.st_ctime_ns

def arrived(name, size, mtime, expected):
    path = folder / name
    found = path.lstat()
    if not stat.S_ISREG(found.st_mode) or (found.st_size, int(found.st_mtime)) != (int(size), int(mtime)):
        return False
    if found.st_flags & stat.SF_DATALESS:
        if path not in requested:
            requested.add(path)
            subprocess.run(
                ["/usr/bin/osascript", "-l", "JavaScript", "-e", {DOWNLOAD!r}, str(path)],
                capture_output=True, check=False,
            )
        return False
    if path not in checked or checked[path][0] != version(found):
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if version(path.lstat()) != version(found):
            return False
        checked[path] = version(found), actual
    return checked[path][1] == expected

signal.signal(signal.SIGALRM, timed_out)
signal.setitimer(signal.ITIMER_REAL, float(sys.argv[1]))
files = list(batched(sys.argv[2:], 4, strict=True))
while True:
    complete = True
    for item in files:
        try:
            if not arrived(*item):
                complete = False
        except OSError:
            complete = False
    if complete:
        print("arrived")
        break
    time.sleep(1)
"""


class ShareError(Exception):
    pass


class Placed(NamedTuple):
    name: str
    size: int
    mtime: int
    sha256: str


def existing(argument: str) -> Path:
    path = Path(argument).expanduser()
    if not path.exists():
        raise ShareError(f"{argument} does not exist")
    return path.resolve()


def this_host() -> str:
    done = subprocess.run(
        ["/usr/sbin/scutil", "--get", "HostName"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip()


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def packed(source: Path, scratch: Path) -> Path:
    if source.is_file():
        return source
    archive = scratch / f"{source.name}.zip"
    done = subprocess.run(
        ["/usr/bin/ditto", "-c", "-k", "--keepParent", str(source), str(archive)],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise ShareError(f"could not zip {source}: {done.stderr.strip()}")
    return archive


def locate(who: str) -> str:
    if not SESSION_TAB.exists():
        raise ShareError(f"{SESSION_TAB} is not installed, so {who} cannot be found")
    done = subprocess.run(
        [str(SESSION_TAB), who], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        reason = done.stderr.strip()
        raise ShareError(reason if reason != "" else f"no session {who} was found")
    return done.stdout.strip()


def run_remote(host: str, command: list[str]) -> str:
    return mac_in_use.run_there(host, command)


def copy_to(host: str, source: Path, destination: str) -> None:
    _ = hosts.rex(host, "cp", str(source), f":{destination}")


def origin_folder(source: Path) -> str:
    origin = f"{this_host()}:{source}"
    return hashlib.sha256(origin.encode()).hexdigest()[:ORIGIN_DIGITS]


def for_an_agent(sources: list[Path], who: str) -> int:
    _, _, host = locate(who).partition("@")
    if host == "":
        for source in sources:
            print(source)
        return 0
    with tempfile.TemporaryDirectory() as scratch:
        for source in sources:
            sendable = packed(source, Path(scratch))
            folder = origin_folder(source)
            shown = run_remote(
                host,
                [PYTHON, "-I", "-c", PREPARE_INBOX, folder, str(KEEP_DAYS)],
            )
            home = shown.strip().splitlines()[-1] if shown.strip() != "" else ""
            if home == "":
                raise ShareError(f"{host} did not say where its home folder is")
            destination = f"{home}/{INBOX}/{folder}/{sendable.name}"
            copy_to(host, sendable, destination)
            print(destination)
    print(f"That path is on {host}, not on this Mac.", file=sys.stderr)
    return 0


@contextmanager
def one_share_at_a_time() -> Generator[None]:
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "tyler.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_records() -> dict[str, dict[str, str]]:
    path = STATE / "tyler.json"
    if not path.exists():
        return {}
    return cast("dict[str, dict[str, str]]", json.loads(path.read_text()))


def write_records(records: dict[str, dict[str, str]]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    path = STATE / "tyler.json"
    partial = path.with_suffix(".json.partial")
    _ = partial.write_text(json.dumps(records, indent=2, sort_keys=True))
    partial.replace(path)


def numbered(name: str, number: int) -> str:
    path = Path(name)
    return f"{path.stem} {number}{path.suffix}"


def free_name(folder: Path, name: str) -> str:
    number = 2
    while (folder / numbered(name, number)).exists():
        number += 1
    return numbered(name, number)


def place(
    sendable: Path,
    origin: str,
    folder: Path,
    records: dict[str, dict[str, str]],
    said: list[str],
) -> Placed:
    content = digest(sendable)
    record = records.get(origin)
    name = record["name"] if record is not None else sendable.name
    target = folder / name
    current = digest(target) if target.is_file() else None
    ours = current is None or (record is not None and current == record["sha256"])
    if not ours and current != content:
        other = free_name(folder, name)
        said.append(
            f"{name} in {SHARED_FOLDER} is a different file, "
            f"so this one is saved as {other}."
        )
        name = other
        target = folder / name
        current = None
    if current == content:
        said.append(f"{name} is already there and unchanged.")
    else:
        partial = folder / f".{name}.partial"
        shutil.copyfile(sendable, partial)
        partial.replace(target)
    records[origin] = {"name": name, "sha256": content}
    found = target.stat()
    return Placed(name, found.st_size, int(found.st_mtime), content)


def in_words(names: list[str]) -> tuple[str, str]:
    if len(names) == 1:
        return names[0], "is"
    return f"{', '.join(names[:-1])} and {names[-1]}", "are"


def arrived_on(host: str, placed: list[Placed]) -> bool:
    command = [PYTHON, "-I", "-c", CHECK_ARRIVAL, str(ARRIVAL_SECONDS)]
    for item in placed:
        command.extend((item.name, str(item.size), str(item.mtime), item.sha256))
    try:
        return run_remote(host, command).strip() == "arrived"
    except hosts.HostError as error:
        print(f"share-file: {error}", file=sys.stderr)
        return False


def for_tyler(sources: list[Path]) -> int:
    if not ICLOUD_DRIVE.is_dir():
        raise ShareError(
            "iCloud Drive is not on this Mac, so there is nowhere to put it"
        )
    folder = ICLOUD_DRIVE / SHARED_FOLDER
    folder.mkdir(exist_ok=True)
    said: list[str] = []
    placed: list[Placed] = []
    with one_share_at_a_time(), tempfile.TemporaryDirectory() as scratch:
        records = read_records()
        for source in sources:
            origin = f"{this_host()}:{source}"
            placed.append(
                place(packed(source, Path(scratch)), origin, folder, records, said)
            )
            write_records(records)
    for line in said:
        print(line)
    names, verb = in_words([item.name for item in placed])
    survey = mac_in_use.survey()
    where = f"in iCloud Drive, in the folder {SHARED_FOLDER}"
    if survey.silent != []:
        silent = ", ".join(survey.silent)
        print(
            f"Not confirmed: {silent} did not answer, so I cannot see whether "
            f"{names} reached the Mac he is using. It is saved here and iCloud "
            "will deliver it."
        )
        print(f"Tell Tyler: {names} will arrive {where}, when his Mac is back online.")
        return LATER
    mac = mac_in_use.in_use(survey.macs)
    if mac.remote_host is None:
        print(f"Tell Tyler: {names} {verb} {where}.")
        return 0
    if arrived_on(mac.remote_host, placed):
        print(f"Confirmed on {mac.remote_host}: {names} {verb} there.")
        print(f"Tell Tyler: {names} {verb} {where}.")
        return 0
    print(f"Not confirmed: could not verify the contents on {mac.remote_host}.")
    print(
        f"Tell Tyler: I saved {names} {where}. I couldn't confirm delivery to your Mac yet."
    )
    return LATER


def main() -> int:
    arguments = sys.argv[1:]
    if len(arguments) < MINIMUM_ARGUMENTS or "" in arguments:
        print(__doc__, file=sys.stderr)
        return USAGE
    *paths, who = arguments
    try:
        sources = [existing(path) for path in paths]
        if who.lower() == TYLER:
            return for_tyler(sources)
        return for_an_agent(sources, who)
    except (ShareError, hosts.HostError) as error:
        print(f"share-file: {error}", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
