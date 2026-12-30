#!/opt/homebrew/bin/python3
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

NAME = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}"
THREAD = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
USAGE = "usage: codex-job NAME COMMAND [ARG...] | codex-job --notify ATTEMPT"


def run_job(command: list[str], log: Path) -> int:
    with log.open("xb") as output:
        try:
            result = subprocess.run(
                command,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        except OSError as error:
            _ = output.write(f"{error}\n".encode(errors="replace"))
            return 127 if isinstance(error, FileNotFoundError) else 126
    return 128 - result.returncode if result.returncode < 0 else result.returncode


def notify(thread: str, attempt: Path, status: int) -> bool:
    message = f"codex-job {attempt.name} exited {status}. Log {attempt / 'output.log'}"
    command = ["agent-send", "--key", f"job-{attempt.name}", thread, message]
    for _ in range(2):
        try:
            sent = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            print(error, file=sys.stderr)
            continue
        if sent.returncode == 0 and sent.stdout.startswith(
            (f"accepted {thread} ", f"consumed {thread} ")
        ):
            print(sent.stdout, end="")
            return True
        print(
            f"agent-send gave no receipt. {sent.stderr}{sent.stdout}".rstrip(),
            file=sys.stderr,
        )
    return False


def report_failure(attempt: Path) -> None:
    print(
        f"Retry only the notice with codex-job --notify {attempt.name}", file=sys.stderr
    )
    suffix = attempt.suffix
    _ = subprocess.run(
        [
            "agent-ledger",
            "feedback",
            "--project",
            "dotfiles",
            "Codex job completion has no confirmed delivery",
            "--evidence",
            (
                f"No receipt after two sends for attempt ending {suffix} in the reporting thread. "
                "Check the saved exit and output in its local jobs folder. Retry only the notice."
            ),
        ],
        check=False,
    )


def main(args: list[str]) -> int:
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if re.fullmatch(THREAD, thread) is None:
        sys.exit("codex-job needs an exact CODEX_THREAD_ID")
    jobs = Path.home() / ".local/state/agents/jobs" / thread
    if len(args) <= 1:
        sys.exit(USAGE)
    name, command = args[0], args[1:]
    if name == "--notify":
        if (
            len(command) != 1
            or re.fullmatch(rf"{NAME}\.[a-z0-9_]{{8}}", command[0]) is None
        ):
            sys.exit(USAGE)
        attempt = jobs / command[0]
        if attempt.is_symlink() or any(
            file.is_symlink() or not file.is_file()
            for file in (attempt / "output.log", attempt / "exit")
        ):
            sys.exit("No such job in this thread")
        status = int((attempt / "exit").read_text())
        return 0 if notify(thread, attempt, status) else 1
    if re.fullmatch(NAME, name) is None:
        sys.exit(USAGE)
    if any(Path(word).name == "ci-wait" for word in command):
        sys.exit("Run ci-wait on its own. It sends its own result.")
    jobs.mkdir(mode=0o700, parents=True, exist_ok=True)
    attempt = Path(tempfile.mkdtemp(prefix=f"{name}.", dir=jobs))
    log = attempt / "output.log"
    print(f"codex-job {attempt.name} log {log}", file=sys.stderr, flush=True)
    status = run_job(command, log)
    try:
        _ = (attempt / "exit").write_text(f"{status}\n")
        if not notify(thread, attempt, status):
            report_failure(attempt)
    except OSError as error:
        print(f"codex-job {attempt.name} exited {status}. {error}", file=sys.stderr)
    return status


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError) as error:
        sys.exit(f"codex-job: {error}")
