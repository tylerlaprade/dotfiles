#!/opt/homebrew/bin/python3
"""Usage: agent-trailers MESSAGE_FILE [SOURCE [COMMIT]]

Git's prepare-commit-msg hook for every repository, run through agent-trailers.sh (hook.agent-trailers in
.gitconfig). Every commit is in Tyler's name, so a commit an agent makes says which session made it in its trailers:
the session's name, its id, the lead it works for (~/Code/agents/lib/leads.py), which for a session another
harness's session started is that session's lead, and its harness. What can't be read is
written as unknown with the reason, and the commit goes ahead. A trailer already there with the same value is not
added again, so amending keeps one copy, and amending another session's commit adds the amender's beside it.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from agent_session import Session, SessionError, current_session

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


def session_words(session: Session) -> list[str]:
    return [session.id, session.name, session.folder]


def starter_words(session: Session) -> list[str]:
    return [] if session.started_by is None else session_words(session.started_by)


def lead_of(session: Session) -> str:
    try:
        result = subprocess.run(
            [LEADS, "owner", *session_words(session), *starter_words(session)],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as error:
        return f"unknown ({LEADS} did not run: {error.strerror})"
    lead = result.stdout.strip()
    if result.returncode != 0 or lead == "":
        complaint = result.stderr.strip().splitlines()
        reason = "no output" if complaint == [] else complaint[-1]
        return f"unknown (leads owner exited {result.returncode}: {reason})"
    return lead


def trailers() -> dict[str, str]:
    try:
        session = current_session()
    except SessionError as error:
        return {"Agent-Harness": f"unknown ({error})"}
    if session is None:
        return {}
    return {
        "Agent-Session": session.name
        if session.name != ""
        else f"unknown ({session.harness} supplied no session name)",
        "Agent-Session-Id": session.id
        if session.id != ""
        else f"unknown ({session.harness} supplied no session id)",
        "Agent-Lead": lead_of(session),
        "Agent-Harness": session.harness,
    }


def add_trailers(message_file: str) -> None:
    known = [
        f"--trailer={key}: {value}" for key, value in trailers().items() if value != ""
    ]
    if known == []:
        return
    subprocess.run(
        [
            "git",
            "interpret-trailers",
            "--in-place",
            "--if-exists",
            "addIfDifferent",
            *known,
            message_file,
        ],
        check=True,
    )


def main() -> int:
    match sys.argv[1:]:
        case [message_file, *_]:
            add_trailers(message_file)
            return 0
        case _:
            print(__doc__, file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
