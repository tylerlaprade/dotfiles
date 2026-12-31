#!/opt/homebrew/bin/python3 -I
from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import select
import sqlite3
import subprocess
import sys
import termios
import time
import tty
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, cast

HERE = Path(__file__).absolute().parent
STATE = Path.home() / ".local/state/review-steps"
SYNC = Path.home() / "Code/dotfiles/scripts/sync"
BROWSER = str(SYNC / "browser-settings.sh")


class Step(NamedTuple):
    words: str
    action: Callable[[], bool]
    retry: str


class Job(NamedTuple):
    name: str
    title: str
    why: str
    steps: tuple[Step, ...]


def prompt(words: str, seconds: int = 0) -> bool:
    print(f"\n{words}")
    fd = sys.stdin.fileno()
    settings = termios.tcgetattr(fd)
    deadline = time.time() + seconds
    try:
        tty.setcbreak(fd)
        while True:
            if seconds > 0:
                left = deadline - time.time()
                if left <= 0:
                    print("\rCopy expired. Press Return to copy again.\033[K")
                    return False
                print(
                    f"\r{int(left) + 1} seconds left. Press Return when saved.",
                    end="",
                    flush=True,
                )
                if len(select.select([fd], [], [], min(left, 1))[0]) == 0:
                    continue
            key = os.read(fd, 1)
            if key in (b"", b"\x1b"):
                raise SystemExit
            if key in (b"\r", b"\n"):
                print()
                return seconds == 0 or time.time() < deadline
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, settings)


def ok(*command: str) -> bool:
    return subprocess.run(command, check=False).returncode == 0


def save_copy() -> bool:
    copy = subprocess.Popen(
        [HERE / "bin/copy-backup-key"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if copy.stderr is None:
        return False
    with copy.stderr as notice:
        if not notice.readline().startswith(b"Paste into Passwords now."):
            return False
    return prompt(
        "Open Passwords, click +, name the entry Agent backup key, paste into Password and save.",
        60,
    )


def audio_types() -> dict[str, str]:
    apps: dict[str, str] = json.loads(
        (SYNC.parent / "setup/default-apps.json").read_text()
    )
    return {k: v for k, v in apps.items() if v == "com.apple.quicktimeplayerx"}


def handlers() -> dict[str, str]:
    data = subprocess.check_output(
        ["swift", SYNC.parent / "setup/default-apps.swift", *audio_types()]
    )
    result: dict[str, str] = json.loads(data.lower())
    return result


def quicktime_ready() -> bool:
    return handlers() == audio_types()


def confirm_audio() -> bool:
    ok(str(SYNC / "sync-macos-defaults.py"), "--confirm-default-apps")
    return quicktime_ready()


def browsers() -> bool:
    if not ok(
        "open",
        "-g",
        "x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders",
    ):
        return False
    prompt(
        "Under Dotfiles Settings Sync, turn on Brave Browser and Google Chrome, then press Return."
    )
    return ok(BROWSER, "--check") and ok(BROWSER)


def clear_alerts() -> bool:
    db = Path.home() / "Library/Group Containers/group.com.apple.usernoted/db2/db"
    apps = {
        "com.apple.btmnotificationagent": "App Background Activity",
        "com.apple.scripteditor2": "Script Editor",
        "com.meta.endo": "Muse",
    }
    try:
        with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as connection:
            rows: list[tuple[str, int]] = connection.execute(
                "SELECT identifier,count(*) FROM record JOIN app USING(app_id) WHERE identifier IN (?,?,?) GROUP BY identifier",
                tuple(apps),
            ).fetchall()
            left = [f"{apps[name]} ({count})" for name, count in rows]
        if len(left) > 0:
            prompt("Still showing: " + ", ".join(left) + ". Press Return to continue.")
    except sqlite3.Error:
        prompt("Could not count the remaining alerts. Press Return to continue.")
    return True


def mute() -> bool:
    return ok("sudo", "/usr/sbin/nvram", "StartupMute=%01") and subprocess.check_output(
        ["nvram", "StartupMute"]
    ).split() == [b"StartupMute", b"%01"]


AIR = (
    Job(
        "backup",
        "2 minutes: save the backup key",
        "A spare key lets you open the iCloud backup if you lose this Mac.",
        (
            Step(
                "Press Return to copy the key for 60 seconds.",
                save_copy,
                "Press Return for a fresh copy.",
            ),
            Step(
                "Copy the password from the saved entry, then press Return for a hidden prompt.",
                lambda: ok(str(HERE / "bin/check-backup-key")),
                "Check iCloud Drive and copy the password from Agent backup key again.",
            ),
        ),
    ),
    Job(
        "audio",
        "1 minute: open audio in QuickTime",
        "Five audio formats still need your OK to open in QuickTime Player.",
        (
            Step(
                "Press Return and confirm QuickTime Player in each dialog.",
                confirm_audio,
                "Check for a dialog behind this window and try again.",
            ),
        ),
    ),
)
PRO = (
    Job(
        "pro",
        "3 minutes: finish MacBook Pro setup",
        "Sync browser settings, clear old alerts and silence the startup chime.",
        (
            Step(
                "Press Return to open Files & Folders on the Pro.",
                browsers,
                "Check both switches under Dotfiles Settings Sync and try again.",
            ),
            Step(
                "Clear the notices on the right, keep any from ChatGPT you still want, then press Return.",
                clear_alerts,
                "Check Notification Center and try again.",
            ),
            Step(
                "Press Return to silence the startup chime, then enter the Pro password if asked.",
                mute,
                "Check the Pro password and try again.",
            ),
        ),
    ),
)


def progress(job: Job) -> int:
    path = STATE / job.name
    return int(path.read_text()) if path.exists() else 0


def finished(job: Job) -> bool:
    return progress(job) == len(job.steps)


def run(job: Job) -> None:
    print(
        job.why,
        "\nEsc or closing saves your place until tomorrow or the next Rex restart.",
    )
    while not finished(job):
        index = progress(job)
        step = job.steps[index]
        prompt(step.words)
        try:
            success = step.action()
        except OSError, subprocess.CalledProcessError, ValueError:
            success = False
        if not success:
            print(step.retry)
            continue
        pending = STATE / (job.name + ".next")
        pending.write_text(str(index + 1))
        pending.replace(STATE / job.name)
        print("Done.", flush=True)
    time.sleep(1)


class Tabs:
    def __init__(self, rex: str) -> None:
        self.rex = rex

    def call(self, *args: str) -> str:
        return subprocess.check_output(
            [self.rex, "--autostart=false", *args], text=True
        )

    def open_step(self, job: Job) -> tuple[str, str]:
        listing: dict[str, list[dict[str, str]]] = json.loads(self.call("ls", "--json"))
        sessions = listing.get("sessions", [])
        review = next(
            (s["session_id"] for s in sessions if s.get("label") == "Review"), None
        )
        args = (
            "--shell=none",
            "--json",
            "--",
            str(Path(sys.argv[0]).absolute()),
            job.name,
        )
        if review is None:
            created: dict[str, object] = json.loads(
                self.call("new", "Review", "--window", job.title, *args)
            )
            opened = cast("list[dict[str,object]]", created["initial_windows"])[0]
            self.call("session", "move", str(created["session_id"]), "--index", "1")
        else:
            opened: dict[str, object] = json.loads(
                self.call(
                    "window", "new", "-s", review, "--focus=false", job.title, *args
                )
            )
        return str(opened["window_id"]), cast("list[str]", opened["block_ids"])[0]

    def retire_shell(self, job: Job, window: str, block: str) -> None:
        view = subprocess.run(
            [self.rex, "--autostart=false", "window", "inspect", window, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if view.returncode != 0:
            return
        saved: dict[str, str] = json.loads(view.stdout)
        if saved.get("label") != job.title or saved.get("focused_block_id") != block:
            return
        process: dict[str, dict[str, object]] = json.loads(
            self.call(
                "api",
                "call",
                "-s",
                saved["session_id"],
                "com.superlogical.terminal.process",
                json.dumps({"block_id": block}),
            )
        )
        child = process.get("child", {})
        if (
            child.get("name") in ("rex", "zsh")
            and process.get("foreground", child) == child
        ):
            self.call("block", "close", block)


def resume_tab(receipt: Path, tabs: Tabs, job: Job, instance: str) -> str | None:
    if not receipt.exists():
        return None
    prior, *details = receipt.read_text().split()
    if len(details) == 1:
        if prior == instance:
            midnight = dt.datetime.combine(
                dt.date.fromisoformat(details[0]), dt.time.min
            ).timestamp()
            time.sleep(max(0, midnight - time.time()))
        return None
    window, block = details
    if prior == instance:
        return window
    tabs.retire_shell(job, window, block)
    return None


def watch(rex: str, jobs: tuple[Job, ...]) -> None:
    tabs = Tabs(rex)
    with (STATE / "watch").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status: dict[str, str] = json.loads(tabs.call("server", "status", "--json"))
        instance = status["instance_id"]
        for job in jobs:
            receipt = STATE / (job.name + ".tab")
            while not finished(job):
                window = resume_tab(receipt, tabs, job, instance)
                if window is None:
                    window, block = tabs.open_step(job)
                    receipt.write_text(f"{instance} {window} {block}")
                result = subprocess.run(
                    [rex, "--autostart=false", "wait", window], check=False
                )
                if result.returncode not in (0, 3):
                    raise SystemExit(result.returncode)
                if finished(job):
                    receipt.unlink()
                else:
                    tomorrow = dt.datetime.now().astimezone().date() + dt.timedelta(
                        days=1
                    )
                    receipt.write_text(f"{instance} {tomorrow}")


if __name__ == "__main__":
    STATE.mkdir(parents=True, exist_ok=True)
    role = subprocess.check_output([HERE / "bin/machine-role.sh"], text=True).strip()
    queue = {"personal": AIR, "agent": PRO}[role]
    if sys.argv[1] == "--watch":
        watch(sys.argv[2], queue)
    else:
        run(next(job for job in queue if job.name == sys.argv[1]))
