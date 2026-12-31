#!/opt/homebrew/bin/python3
from __future__ import annotations

import shlex
import sys

import hosts

WINDOWS_RECALL = [
    "pymanager.exe",
    "exec",
    "-V:>=3.14",
    "-X",
    "utf8",
    ".agents/skills/recall/scripts/recall.py",
]

UNREACHED = 255


def rex_host(name: str) -> str:
    for local in (True, False):
        labels = [label for label, _ in hosts.listed_hosts(local=local)]
        if name in labels:
            return name
        called = hosts.hosts_called(name, local=local)
        if called != []:
            return called[0]
    raise hosts.HostError(f"no Rex host is called {name}")


def recall_arguments(command: str) -> list[str]:
    words = shlex.split(command)
    return words[words.index("recall") + 1 :]


def run(name: str, command: str) -> hosts.Ran:
    host = rex_host(name)
    session = hosts.first_session(host)
    if hosts.is_windows(host):
        return hosts.run_in_block(
            host, session, [*WINDOWS_RECALL, *recall_arguments(command)], windows=True
        )
    return hosts.run_in_block(host, session, ["sh", "-c", command], windows=False)


def main() -> None:
    name, command = sys.argv[1:]
    try:
        ran = run(name, command)
    except hosts.HostError as error:
        print(error, file=sys.stderr)
        sys.exit(UNREACHED)
    print(ran.shown)
    if ran.exit_code is None:
        print(f"{name} did not say how recall ended", file=sys.stderr)
        sys.exit(UNREACHED)
    sys.exit(ran.exit_code)


if __name__ == "__main__":
    main()
