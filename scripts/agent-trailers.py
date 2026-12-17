#!/opt/homebrew/bin/python3
"""Usage: agent-trailers [--without-names] MESSAGE_FILE [SOURCE [COMMIT]]

Git's prepare-commit-msg hook for every repository, run through agent-trailers.sh (hook.agent-trailers in
.gitconfig). Every commit is in Tyler's name, so a commit an agent makes says which session made it in its trailers:
the session's name, its id, the lead it works for (~/Code/agents/lib/leads.py), which for a session another
harness's session started is that session's lead, and its harness. What can't be read is
written as unknown with the reason, and the commit goes ahead. A trailer already there with the same value is not
added again, so amending keeps one copy, and amending another session's commit adds the amender's beside it.

With --without-names, which a public repository's own Git config sets, the commit carries only the session's id and
harness, since the session's and the lead's names come from Tyler's private setup.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

from agent_session import Session, SessionError, current_session, normalized_harness

LEADS = (
    Path.home()
    / ".local"
    / "share"
    / "agents"
    / "current"
    / "bossman"
    / "bin"
    / "leads"
)


def lead_of(session: Session) -> str:
    harness = normalized_harness(session.harness)
    if harness is None or session.id == "":
        return "unknown (native session identity or harness is missing)"
    try:
        result = subprocess.run(
            [LEADS, "resolve", session.id, "--harness", harness],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as error:
        return f"unknown ({LEADS} did not run: {error.strerror})"
    if result.returncode != 0:
        complaint = result.stderr.strip().splitlines()
        reason = "no output" if complaint == [] else complaint[-1]
        return f"unknown (leads resolve exited {result.returncode}: {reason})"
    try:
        record: object = json.loads(result.stdout)
    except ValueError:
        return "unknown (leads resolve returned invalid native session metadata)"
    native = cast("dict[str,object]", record) if isinstance(record, dict) else {}
    if native.get("sessionId") != session.id or native.get("harness") != harness:
        return "unknown (leads resolve did not verify this session's native harness and ID)"
    owner = native.get("owner")
    return (
        owner
        if isinstance(owner, str) and owner != ""
        else "unknown (the verified native session has no logical owner)"
    )


def trailers(*, names: bool) -> dict[str, str]:
    try:
        session = current_session()
    except SessionError as error:
        return {"Agent-Harness": f"unknown ({error})" if names else "unknown"}
    if session is None:
        return {}
    identity = {
        "Agent-Session-Id": session.id
        if session.id != ""
        else f"unknown ({session.harness} supplied no session id)",
        "Agent-Harness": session.harness,
    }
    if not names:
        return identity
    return {
        "Agent-Session": session.name
        if session.name != ""
        else f"unknown ({session.harness} supplied no session name)",
        "Agent-Session-Id": identity["Agent-Session-Id"],
        "Agent-Lead": lead_of(session),
        "Agent-Harness": identity["Agent-Harness"],
    }


def add_trailers(message_file: str, *, names: bool = True) -> None:
    parsed = subprocess.run(
        ["git", "interpret-trailers", "--parse", message_file],
        capture_output=True,
        text=True,
        check=True,
    )
    existing = {
        (key.casefold(), value)
        for line in parsed.stdout.splitlines()
        if (separator := line.find(": ")) >= 0
        for key, value in [(line[:separator], line[separator + 2 :])]
    }
    known = [
        f"--trailer={key}: {value}"
        for key, value in trailers(names=names).items()
        if value != "" and (key.casefold(), value) not in existing
    ]
    if known == []:
        return
    subprocess.run(
        [
            "git",
            "interpret-trailers",
            "--in-place",
            "--if-exists",
            "add",
            *known,
            message_file,
        ],
        check=True,
    )


def main() -> int:
    match sys.argv[1:]:
        case ["--without-names", message_file, *_]:
            add_trailers(message_file, names=False)
            return 0
        case [message_file, *_]:
            add_trailers(message_file)
            return 0
        case _:
            print(__doc__, file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
