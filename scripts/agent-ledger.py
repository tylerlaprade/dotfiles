#!/opt/homebrew/bin/python3
"""Record who owns each piece of agent work, and what agents say isn't working, as issues in tylerlaprade/agents.

Each issue carries the session that owns it (owner:NAME) and the project it
touches (project:NAME). An open issue with an owner is being worked on,
unless it is labeled waiting, in which case its latest note says what it
waits on. A closed issue is done, or dropped when closed as not planned,
and its last note gives the reason. Feedback is labeled feedback and has no
owner until Bossman triages it: Bossman either gives it an owner or drops it.
New work, and a change to waiting or working, names with --check where its
state can be checked (a URL, a command, a file, a queue card, an issue), so a
later reader checks that source instead of trusting the note's claims.
A command check runs on every stuck scan, so one that prompts a model or reads
another Mac is refused.
A check never names the item itself, and a change of owner with no --check
carries forward the item's latest check that names somewhere else. An owner
handed over by name alone is bound to the first session of exactly that name
to run checked or update on the item.
A note says what an item waits on or what changed, never what a check saw,
because a reader would take it as live. One that may read that way is added
with a hint. `checked N` records on this Mac a manual check of item N, which
`list --stale` counts.
A CI run files no feedback: it prints what it would have filed and fails.
Feedback is saved on this Mac before sending. List shows pending submissions
in ~/.local/state/agent-ledger/unfiled. Use retry-feedback to send rejected
submissions again or recover receipts for an uncertain create, which is sent
again once GitHub still shows no receipt 15 minutes after the last try.
"""

from __future__ import annotations

import argparse
import fcntl
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, NotRequired, Protocol, TypedDict, cast
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_session import SessionError, current_session, normalized_harness

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Mapping, Sequence

type JSON = dict[str, object]

parse_json: Callable[[str], object] = json.loads

LEDGER = "tylerlaprade/agents"
OWNER = "owner:"
PROJECT = "project:"
WAITING = "waiting"
FEEDBACK = "feedback"
CHECK = "Check: "
SOURCE_KINDS = (
    "a URL, `a command`, a file that exists, HOST:path on another Mac, "
    "card:<queue card id>, or owner/repo#N"
)
URL = re.compile(r"https?://\S+")
CARD = re.compile(r"card:[a-z0-9-]+")
WAITS_ON_TYLER = re.compile(r"^card:|last-messages .*--tyler\b")
WORKER_LINE = re.compile(
    rf"(?:{CHECK}.*\blast-messages |Worker: [^(]*\()(?P<session>[0-9a-f]{{8}}(?:-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}})\b"
)
ISSUE = re.compile(r"([\w.-]+/[\w.-]+)?#\d+")
REMOTE_PATH = re.compile(r"[\w.-]+:(/|~/)\S*")
SOURCE_PATTERNS = (URL, CARD, ISSUE, REMOTE_PATH)
SNAPSHOT = re.compile(r"(/\.local/share/(?:agents|dotfiles)/)[0-9a-f]{40}\b")
OBSERVATION = re.compile(
    r"\bre-?checked\b|\bas of\b"
    r"|\b(?:was|were)\b[^.]{0,40}?\bat (?:[01]?\d|2[0-3]):[0-5]\d\b",
    re.IGNORECASE,
)
TITLE_LIMIT = 120
NOTE_PREVIEW = 160
ISSUE_FIELDS = "number,title,body,labels,updatedAt,comments,url"
LIST_OPEN = (
    "issue",
    "list",
    "--repo",
    LEDGER,
    "--state",
    "open",
    "--limit",
    "1000",
    "--json",
    ISSUE_FIELDS,
)
LIST_OPEN_TEXT = (*LIST_OPEN[:-1], "number,title,body,comments,createdAt")
PROVENANCE = re.compile(r"From .+, in /.*\.")
GH_TIMEOUT_SECONDS = 60
RECEIPT_SHOWS_WITHIN = timedelta(minutes=15)
NO_ADDRESS_FOUND = re.compile(r"^error connecting to \S+$", re.MULTILINE)
CLAUDE_SESSIONS = Path.home() / ".claude" / "sessions"
STATE = Path.home() / ".local" / "state" / "agent-ledger"
UNFILED = STATE / "unfiled"
CHECKED = STATE / "checked.json"
CODEX_THREADS = Path.home() / ".codex" / "session_index.jsonl"
NATIVE_SESSIONS = Path.home() / ".local/state/agents/codex-relief/sessions.json"
OWNER_MARKER = "<!-- agent-owner "
LEADS = Path.home() / ".local/share/agents/current/bossman/bin/leads"
AGENTS_LIB = Path.home() / ".local/share/agents/current/lib"


class LedgerError(Exception):
    def __init__(
        self, message: str, status: int | None = None, *, unsent: bool = False
    ) -> None:
        super().__init__(message)
        self.status = status
        self.unsent = unsent


class LedgerChecks(Protocol):
    def refusal(self, command: str, /) -> str | None: ...


class Submission(TypedDict):
    reporter: str
    created: str
    payload: JSON
    uncertain: bool
    tried: NotRequired[str]
    error: str


@dataclass(frozen=True)
class Session:
    name: str
    source: str
    id: str = ""
    harness: str = ""


class Args(argparse.Namespace):
    run: Callable[[Args], None]
    as_name: str | None = None
    work: str = ""
    number: int = 0
    note: str = ""
    reason: str = ""
    summary: str = ""
    evidence: str = ""
    fit_summary: bool = False
    fit_reason: bool = False
    text: str = ""
    since: datetime | None = None
    check: Sequence[str] = ()
    project: str | None = None
    owner: str | None = None
    owner_session: str | None = None
    owner_harness: str | None = None
    waiting: bool | None = None
    dropped: bool = False
    mine: bool = False
    feedback: bool = False
    stale: float | None = None
    json: bool = False


def read_json(path: Path) -> JSON:
    try:
        value = parse_json(path.read_text())
    except OSError, ValueError:
        return {}
    return cast("JSON", value) if isinstance(value, dict) else {}


def codex_thread_name(thread: str, index: Path) -> str | None:
    try:
        lines = index.read_text().splitlines()
    except OSError:
        return None
    name = None
    for line in lines:
        try:
            row = parse_json(line)
        except ValueError:
            continue
        if isinstance(row, dict) and cast("JSON", row).get("id") == thread:
            name = cast("JSON", row).get("thread_name")
    return name if isinstance(name, str) else None


def find_session(
    as_name: str | None,
    environ: Mapping[str, str] = os.environ,
    claude_sessions: Path = CLAUDE_SESSIONS,
    codex_threads: Path = CODEX_THREADS,
) -> Session:
    try:
        native = current_session(
            environ=environ,
            claude_sessions=claude_sessions,
            codex_threads=codex_threads,
        )
    except SessionError as error:
        if as_name in (None, ""):
            sys.exit(f"agent-ledger: native session identity is unverified: {error}")
        native = None
    name: object = as_name
    if native is None:
        source, session, harness = "", "", ""
    else:
        session, harness = native.id, native.harness
        source = f"{harness} {'thread' if harness == 'Codex' else 'session'} {session}"
        if name in (None, ""):
            name = native.name
        if name in (None, ""):
            records = read_json(NATIVE_SESSIONS).get("records")
            record = (
                cast("JSON", records).get(session)
                if isinstance(records, dict)
                else None
            )
            name = (
                cast("JSON", record).get("name") if isinstance(record, dict) else None
            )
    if (not isinstance(name, str) or name == "") and session != "":
        name = session
    if not isinstance(name, str) or name == "":
        sys.exit(
            "agent-ledger: can't find this session's name. Name the session, or pass --as NAME."
        )
    return Session(name, source, session, harness)


def current_project() -> str:
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    return Path(top.stdout.strip() if top.returncode == 0 else Path.cwd()).name


def project_label(project: str | None) -> str:
    return PROJECT + (
        project if project is not None and project != "" else current_project()
    )


def one_line(text: str, what: str) -> str:

    text = text.strip()
    if text == "" or "\n" in text or len(text) > TITLE_LIMIT:
        sys.exit(
            f"agent-ledger: the {what} must be one line of at most {TITLE_LIMIT} characters."
        )
    return text


def gh(*args: str, payload: JSON | None = None) -> str:
    command = f"gh {' '.join(args[:3])}"
    try:
        result = subprocess.run(
            ["gh", *args],
            input=None if payload is None else json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
            timeout=GH_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as stalled:
        raise LedgerError(
            f"agent-ledger: {command} failed: no reply from GitHub in {GH_TIMEOUT_SECONDS} s"
        ) from stalled
    if result.returncode != 0:
        reply = result.stdout.strip()
        github_reply = "" if reply == "" else f"\n{reply}"
        status = re.search(r"^gh: .* \(HTTP (\d{3})\)$", result.stderr, re.MULTILINE)
        raise LedgerError(
            f"agent-ledger: {command} failed: {result.stderr.strip()}{github_reply}",
            int(status[1]) if status is not None else None,
            unsent=NO_ADDRESS_FOUND.search(result.stderr) is not None,
        )
    return result.stdout


def api(method: str, path: str, payload: JSON | None = None) -> JSON:
    body = [] if payload is None else ["--input", "-"]
    reply = gh("api", "-X", method, f"repos/{LEDGER}/{path}", *body, payload=payload)
    return cast("JSON", parse_json(reply))


def label_names(issue: JSON) -> list[str]:
    labels = cast("list[JSON]", issue.get("labels", []))
    return [str(label.get("name")) for label in labels]


def relabel(
    labels: Sequence[str], *, owner: str | None = None, waiting: bool | None = None
) -> list[str]:
    kept = [
        label
        for label in labels
        if not (owner is not None and label.startswith(OWNER))
        and not (waiting is not None and label == WAITING)
    ]
    return (
        kept
        + ([OWNER + owner] if owner is not None else [])
        + ([WAITING] if waiting is True else [])
    )


def provenance(session: Session, *, owns: bool = False, note: str = "") -> str:
    source = f", {session.source}" if session.source != "" else ""
    return f"From {session.name}{source}, in {Path.cwd()}." + owner_marker(
        session, owns=owns, note=note
    )


def owner_marker(session: Session, *, owns: bool = True, note: str = "") -> str:
    file = note.startswith((CHECK + "/", CHECK + "~/"))
    if session.id == "" and not file:
        return ""
    marker: JSON = {
        "kind": "owner" if owns and session.id != "" else "author",
        "name": session.name,
        "id": session.id,
        "harness": normalized_harness(session.harness),
    }
    if file:
        marker["host"] = socket.gethostname()
    return f"\n\n{OWNER_MARKER}{json.dumps(marker)} -->"


def owner_identity(issue: JSON, owner: str | None) -> JSON:
    comments = cast("list[JSON]", issue.get("comments", []))
    texts = [str(row.get("body", "")) for row in reversed(comments)] + [
        str(issue.get("body", ""))
    ]
    for text in texts:
        for line in reversed(text.splitlines()):
            if not line.startswith(OWNER_MARKER):
                continue
            if not line.endswith(" -->"):
                return {"state": "unresolved", "error": "Incomplete ownership marker"}
            try:
                parsed = parse_json(line[len(OWNER_MARKER) : -4])
            except ValueError:
                return {"state": "unresolved", "error": "Invalid ownership marker JSON"}
            if not isinstance(parsed, dict):
                return {
                    "state": "unresolved",
                    "error": "Ownership marker is not an object",
                }
            marker = cast("JSON", parsed)
            match marker.get("kind", "owner"):
                case "author":
                    continue
                case "owner":
                    pass
                case other:
                    return {
                        "state": "unresolved",
                        "error": f"Unsupported ownership marker kind: {other}",
                    }
            if marker.get("name") != owner:
                continue
            identifier = marker.get("id")
            harness = marker.get("harness")
            namespace = (
                normalized_harness(harness) if isinstance(harness, str) else None
            )
            return (
                {"state": "verified", "id": identifier, "harness": namespace}
                if isinstance(identifier, str)
                and identifier != ""
                and namespace is not None
                else {
                    "state": "unresolved",
                    "id": identifier if isinstance(identifier, str) else None,
                    "harness": namespace,
                }
            )
    return {"state": "legacy"}


def checkable(source: str) -> bool:
    if any(pattern.fullmatch(source) is not None for pattern in SOURCE_PATTERNS):
        return True
    if source.startswith(("/", "~/")):
        return Path(source).expanduser().exists()
    command = source.removeprefix("`").removesuffix("`").split()
    return (
        source.startswith("`")
        and source.endswith("`")
        and len(command) > 0
        and (
            shutil.which(command[0]) is not None
            or Path(command[0]).expanduser().exists()
        )
    )


def refuse_costly_checks(sources: Sequence[str]) -> None:
    commands = [source.strip("`") for source in sources if source.startswith("`")]
    if len(commands) == 0:
        return
    if not (AGENTS_LIB / "ledger_checks.py").is_file():
        raise LedgerError(
            "required ledger check component is missing; install the existing agents tools"
        )
    sys.path.insert(0, str(AGENTS_LIB))
    rules = cast("LedgerChecks", importlib.import_module("ledger_checks"))
    for command in commands:
        refused = rules.refusal(command)
        if refused is not None:
            sys.exit(f"agent-ledger: --check `{command}` can't stand: {refused}.")


def item_history(number: int) -> JSON:
    return cast(
        "JSON",
        parse_json(
            gh("issue", "view", str(number), "--repo", LEDGER, "--json", ISSUE_FIELDS)
        ),
    )


def names_item(source: str, number: int) -> bool:
    item = re.compile(
        rf"(?:https?://github\.com/{re.escape(LEDGER)}/issues/|(?:{re.escape(LEDGER)})?#)"
        rf"{number}(?:[/#?]\S*)?",
        re.IGNORECASE,
    )
    return item.fullmatch(source) is not None


def refuse_self_checks(sources: Sequence[str], number: int) -> None:
    for source in sources:
        if names_item(source, number):
            sys.exit(
                f"agent-ledger: --check {source} names #{number} itself. A check names where the "
                "item's state lives, never this item, or a reader trusts its notes instead of "
                "the live source."
            )


def check_lines(named: Sequence[str], what: str, number: int | None = None) -> str:
    """The note's Check lines. A path into one commit's snapshot of agents or dotfiles is written through the current
    link, because a snapshot is deleted soon after the next commits."""
    sources = [SNAPSHOT.sub(r"\1current", source) for source in named]
    if len(sources) == 0:
        sys.exit(
            f"agent-ledger: {what} needs --check WHERE, so a later reader checks its state there "
            f"instead of trusting the note: {SOURCE_KINDS}."
        )
    if number is not None:
        refuse_self_checks(sources, number)
    unchecked = [source for source in sources if not checkable(source)]
    if len(unchecked) > 0:
        sys.exit(
            f"agent-ledger: nobody can check {', '.join(unchecked)}; --check takes {SOURCE_KINDS}."
        )
    refuse_costly_checks(sources)
    return "\n".join(CHECK + source for source in sources)


def texts_newest_first(issue: JSON) -> list[str]:
    return [
        str(comment.get("body", ""))
        for comment in reversed(cast("list[JSON]", issue.get("comments", [])))
    ] + [str(issue.get("body", ""))]


def check_lines_of(text: str) -> Iterator[str]:
    return (
        line.removeprefix(CHECK).strip()
        for line in text.splitlines()
        if line.startswith(CHECK)
    )


def checks_newest_first(issue: JSON) -> Iterator[str]:
    return (
        source for text in texts_newest_first(issue) for source in check_lines_of(text)
    )


def latest_check(issue: JSON) -> str | None:
    return next(checks_newest_first(issue), None)


def check_marker(text: str) -> JSON:
    result: JSON = {}
    for line in text.splitlines():
        if line.startswith(OWNER_MARKER) and line.endswith(" -->"):
            try:
                marker = parse_json(line[len(OWNER_MARKER) : -4])
            except ValueError:
                return {}
            if isinstance(marker, dict):
                result.update(cast("JSON", marker))
    return result


def latest_check_marker(issue: JSON) -> JSON:
    text = next(
        (text for text in texts_newest_first(issue) if any(check_lines_of(text))), ""
    )
    return check_marker(text)


def carried_checks(number: int) -> list[str]:
    real = next(
        (
            source
            for source in checks_newest_first(item_history(number))
            if not names_item(source, number)
        ),
        None,
    )
    return [real] if real is not None and checkable(real) else []


def signed(note: str, session: Session) -> str:
    return f"{note.strip()}\n\n— {session.name}" + owner_marker(
        session, owns=False, note=note
    )


def status_of(labels: Sequence[str]) -> str:
    if WAITING in labels:
        return "waiting"
    if any(label.startswith(OWNER) for label in labels):
        return "working"
    if FEEDBACK in labels:
        return "untriaged feedback"
    return "unowned"


def labeled(labels: Sequence[str], prefix: str) -> str | None:
    return next(
        (label.removeprefix(prefix) for label in labels if label.startswith(prefix)),
        None,
    )


def updated_at(issue: JSON) -> datetime:
    return datetime.fromisoformat(str(issue["updatedAt"]))


def last_seen(issue: JSON, checked_times: JSON) -> datetime:
    checked = checked_times.get(str(issue["number"]))
    updated = updated_at(issue)
    return (
        max(updated, datetime.fromisoformat(checked))
        if isinstance(checked, str)
        else updated
    )


def latest_note(issue: JSON) -> str | None:
    comments = cast("list[JSON]", issue.get("comments", []))
    for comment in reversed(comments):
        body = str(comment.get("body", ""))
        for raw in body.splitlines():
            line = raw.strip()
            if line == "" or line.startswith((CHECK, OWNER_MARKER, "— ")):
                continue
            if line == "<!-- ask-check-answer -->":
                continue
            if OWNER_MARKER in body and PROVENANCE.fullmatch(line) is not None:
                continue
            return line
    return None


def worker_links(issue: JSON) -> list[JSON]:
    since: dict[str, object] = {}
    for comment in cast("list[JSON]", issue.get("comments", [])):
        for line in str(comment.get("body", "")).splitlines():
            named = WORKER_LINE.match(line)
            if named is not None and "--tyler" not in line:
                _ = since.setdefault(named["session"], comment.get("createdAt"))
    return [{"session": session, "since": at} for session, at in since.items()]


def entry(issue: JSON) -> JSON:
    labels = label_names(issue)
    ownership = owner_identity(issue, labeled(labels, OWNER))
    marker = latest_check_marker(issue)
    return {
        "number": issue["number"],
        "title": issue["title"],
        "url": issue["url"],
        "owner": labeled(labels, OWNER),
        "owner_session": ownership.get("id"),
        "owner_harness": ownership.get("harness"),
        "owner_state": ownership["state"],
        "status": status_of(labels),
        "project": labeled(labels, PROJECT),
        "updated": issue["updatedAt"],
        "latest": latest_note(issue),
        "check": latest_check(issue),
        "check_by": marker.get("name"),
        "check_host": marker.get("host"),
        "workers": worker_links(issue),
    }


def describe(item: JSON, now: datetime) -> str:
    quiet = now - datetime.fromisoformat(str(item["updated"]))
    age = f"{quiet.days}d" if quiet.days != 0 else f"{quiet.seconds // 3600}h"
    owner = "no owner" if item["owner"] is None else item["owner"]
    project = "no project" if item["project"] is None else item["project"]
    line = (
        f"#{item['number']} [{owner}] {item['status']} "
        f"in {project}, quiet {age}: {item['title']}"
    )
    if item["latest"] is not None:
        line += f"\n    latest: {str(item['latest'])[:NOTE_PREVIEW]}"
    if item["status"] in ("waiting", "working"):
        check = item.get("check")
        line += f"\n    check: {check if check is not None else 'none, so nobody can check what it claims'}"
    return line


def claim(args: Args) -> None:
    session = find_session(args.as_name)
    number = args.work.removeprefix("#")
    if number.isdigit():
        refuse_self_checks(args.check, int(number))
        labels = relabel(
            label_names(api("GET", f"issues/{number}")), owner=session.name
        )
        api(
            "POST",
            f"issues/{number}/comments",
            {"body": assignment_marker(session.name, None)},
        )
        issue = api("PATCH", f"issues/{number}", {"labels": labels})
        api(
            "POST",
            f"issues/{number}/comments",
            {"body": provenance(session, owns=True)},
        )
    else:
        checks = check_lines(args.check, "new work")
        issue = api(
            "POST",
            "issues",
            {
                "title": one_line(args.work, "work"),
                "body": f"{checks}\n\n{provenance(session, owns=True, note=checks)}",
                "labels": [
                    OWNER + session.name,
                    project_label(args.project),
                ],
            },
        )
    print(issue["html_url"])


def verified_owner(session_id: str, name: str, harness: str) -> Session:
    if not LEADS.exists():
        raise LedgerError(
            "native owner lookup is unavailable; install the existing agents tools"
        )
    expected = normalized_harness(harness)
    if expected is None:
        raise LedgerError(
            "native owner harness is unknown; supply its verified --owner-harness"
        )
    result = subprocess.run(
        [str(LEADS), "resolve", session_id, "--harness", expected],
        capture_output=True,
        text=True,
        check=False,
    )
    record = (
        read_native_record(result.stdout)
        if result.returncode == 0
        else session_on_another_mac(session_id, result.stderr.strip())
    )
    if record.get("sessionId") != session_id or record.get("harness") != expected:
        raise LedgerError(
            "native owner lookup returned a different or incomplete session"
        )
    return Session(name, "", session_id, expected)


def session_on_another_mac(session_id: str, unresolved: str) -> JSON:
    listing = subprocess.run(
        [str(LEADS), "sessions", "--hosts"],
        capture_output=True,
        text=True,
        check=False,
    )
    if listing.returncode != 0:
        raise LedgerError(
            f"native owner {session_id} could not be resolved here: {unresolved}; "
            f"listing the other Macs' sessions failed: {listing.stderr.strip()}"
        )
    hosts = read_native_record(listing.stdout)
    for node in cast("list[JSON]", hosts["nodes"]):
        record = cast("JSON", node["records"]).get(session_id)
        if isinstance(record, dict):
            return cast("JSON", record)
    unread = "".join(
        f"; {node['host']} could not be asked: {node['error']}"
        for node in cast("list[JSON]", hosts["degraded"])
    )
    raise LedgerError(
        f"native owner {session_id} could not be resolved here: {unresolved}; "
        f"no Mac that answered runs it{unread}"
    )


def record_namespace(value: object) -> str | None:
    record = cast("JSON", value) if isinstance(value, dict) else {}
    harness = record.get("harness")
    return normalized_harness(harness) if isinstance(harness, str) else None


def owner_namespace(session_id: str, actor: Session, explicit: str | None) -> str:
    if explicit is not None:
        namespace = normalized_harness(explicit)
    elif session_id == actor.id:
        namespace = normalized_harness(actor.harness)
    else:
        roles = owner_roles()
        binding = roles.get(session_id)
        namespace = record_namespace(binding)
        if namespace is None:
            result = subprocess.run(
                [str(LEADS), "sessions"], capture_output=True, text=True, check=False
            )
            if result.returncode != 0:
                raise LedgerError(
                    f"native owner namespace discovery failed: {result.stderr.strip()}"
                )
            raw = read_native_record(result.stdout).get(session_id)
            record = cast("JSON", raw) if isinstance(raw, dict) else {}
            namespace = (
                record_namespace(record)
                if record.get("sessionId") == session_id
                else None
            )
    if namespace is None:
        raise LedgerError(
            "native owner namespace is unverified; supply its actual --owner-harness"
        )
    return namespace


def read_native_record(raw: str) -> JSON:
    parsed = parse_json(raw)
    if not isinstance(parsed, dict):
        raise LedgerError("native provider returned no record")
    return cast("JSON", parsed)


def assignment_marker(name: str, owner: Session | None) -> str:
    identity: JSON = {"kind": "owner", "name": name, "id": None, "harness": None}
    if owner is not None:
        identity.update({"id": owner.id, "harness": normalized_harness(owner.harness)})
    return f"\n\n{OWNER_MARKER}{json.dumps(identity)} -->"


def unbound_owner(issue: JSON) -> str | None:
    owner = labeled(label_names(issue), OWNER)
    ownership = owner_identity(issue, owner)
    match ownership["state"]:
        case "legacy":
            return owner
        case "unresolved":
            named_only = "error" not in ownership and ownership.get("id") is None
            return owner if named_only else None
        case "verified":
            return None
        case other:
            raise LedgerError(f"unsupported native owner state: {other}")


def bind_named_owner(number: int, issue: JSON, session: Session) -> bool:
    if (
        session.id == ""
        or normalized_harness(session.harness) is None
        or unbound_owner(issue) != session.name
    ):
        return False
    api("POST", f"issues/{number}/comments", {"body": provenance(session, owns=True)})
    return True


def refuse_empty_note(note: str) -> None:
    if note.strip() == "":
        sys.exit("agent-ledger: the note can't be empty.")


def hint_at_a_recheck(note: str, number: int) -> None:
    observed = OBSERVATION.search(note)
    if observed is not None:
        print(
            f'agent-ledger: the note was added. "{observed[0]}" may read as what a check saw, which a later '
            "reader would take as live. To record a recheck with nothing changed, run "
            f"`agent-ledger checked {number}` instead of adding a note.",
            file=sys.stderr,
        )


def hint_at_delivery(sources: Sequence[str]) -> None:
    if len(sources) > 0 and all(
        WAITS_ON_TYLER.search(source) is not None for source in sources
    ):
        print(
            "agent-ledger: the item is tracked, not delivered. If Tyler has something to look at, compare or play, "
            "it's delivered once it has a tab in Review with a place to answer: "
            "`review-tab [-S host] --check '<tab label>'` says whether it does, and works as this item's --check.",
            file=sys.stderr,
        )


def update_note(args: Args, *, assigning: bool) -> str:
    refuse_empty_note(args.note)
    match args.waiting:
        case True:
            what = "an item marked waiting"
        case False:
            what = "an item marked working"
        case None:
            what = "a note"
    checks = (
        carried_checks(args.number)
        if assigning and len(args.check) == 0
        else args.check
    )
    if args.waiting is None and len(checks) == 0:
        return args.note
    return f"{check_lines(checks, what, args.number)}\n\n{args.note.strip()}"


def update(args: Args) -> None:
    session = find_session(args.as_name)
    if args.owner_harness is not None and args.owner_session is None:
        raise LedgerError("--owner-harness requires --owner-session")
    assigning = args.owner is not None or args.owner_session is not None
    note = update_note(args, assigning=assigning)
    issue = api("GET", f"issues/{args.number}")
    labels = label_names(issue)
    target_name = args.owner if args.owner is not None else labeled(labels, OWNER)
    owner = (
        verified_owner(
            args.owner_session,
            target_name if target_name not in (None, "") else args.owner_session,
            owner_namespace(args.owner_session, session, args.owner_harness),
        )
        if args.owner_session is not None
        else None
    )
    if assigning and target_name is None:
        raise LedgerError(
            "an unowned issue needs --owner NAME before its native owner can be assigned"
        )
    if not assigning and session.id != "" and target_name == session.name:
        bind_named_owner(args.number, item_history(args.number), session)
    if assigning and target_name is not None:
        api(
            "POST",
            f"issues/{args.number}/comments",
            {"body": assignment_marker(target_name, None)},
        )
    changed = relabel(labels, owner=args.owner, waiting=args.waiting)
    if changed != labels:
        api("PATCH", f"issues/{args.number}", {"labels": changed})
    body = signed(note, session)
    if assigning and target_name is not None and owner is not None:
        body += assignment_marker(target_name, owner)
    api("POST", f"issues/{args.number}/comments", {"body": body})
    print(issue["html_url"])
    hint_at_a_recheck(args.note, args.number)
    if args.waiting is True:
        hint_at_delivery(args.check)


def close(args: Args) -> None:
    session = find_session(args.as_name)
    reason = (
        " ".join(args.reason.split())
        if args.fit_reason
        else one_line(args.reason, "reason")
    )
    api("POST", f"issues/{args.number}/comments", {"body": signed(reason, session)})
    issue = api(
        "PATCH",
        f"issues/{args.number}",
        {
            "state": "closed",
            "state_reason": "not_planned" if args.dropped else "completed",
        },
    )
    print(issue["html_url"])


def fitted(summary: str, evidence: str) -> tuple[str, str]:
    """A script's summary as one line within the limit, and the evidence, which opens with the whole summary when it was cut."""
    line = " ".join(summary.split())
    if len(line) <= TITLE_LIMIT:
        return line, evidence
    return line[: TITLE_LIMIT - 1] + "…", f"{line}\n\n{evidence}"


@contextmanager
def locked_submissions() -> Generator[Path]:
    folder = UNFILED / "submissions"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield folder


def read_submission(path: Path) -> Submission:
    return cast("Submission", parse_json(path.read_text()))


def save_json(path: Path, value: object) -> None:
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file)
            file.flush()
            os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def submission_marker(path: Path) -> str:
    return f"<!-- agent-ledger feedback {path.stem} -->"


def recover_receipt(path: Path, submission: Submission) -> str | None:
    marker = submission_marker(path)
    reply = gh(
        "api",
        "--paginate",
        "--jq",
        f'.[] | select((.body // "") | endswith("{marker}")) | .html_url',
        f"repos/{LEDGER}/issues?state=all&per_page=100",
    ).strip()
    if reply != "":
        return reply
    tried = datetime.fromisoformat(submission.get("tried", submission["created"]))
    if datetime.now(UTC) - tried > RECEIPT_SHOWS_WITHIN:
        return None
    raise LedgerError(
        f"Create outcome is uncertain and no receipt is visible for {path.stem}."
    )


def create_feedback(path: Path, payload: JSON) -> str:
    issue = api(
        "POST",
        "issues",
        {**payload, "body": f"{payload['body']}\n\n{submission_marker(path)}"},
    )
    url = issue.get("html_url") if isinstance(issue, dict) else None
    if not isinstance(url, str) or url == "":
        raise LedgerError("GitHub returned no issue URL.")
    return url


def deliver_submission(path: Path, submission: Submission) -> None:
    try:
        url = recover_receipt(path, submission) if submission["uncertain"] else None
        if url is None:
            submission["uncertain"] = True
            submission["tried"] = datetime.now(UTC).isoformat()
            save_json(path, submission)
            try:
                url = create_feedback(path, submission["payload"])
            except FileNotFoundError:
                submission["uncertain"] = False
                raise
            except LedgerError as error:
                if error.unsent or error.status in (
                    400,
                    401,
                    403,
                    404,
                    410,
                    422,
                    429,
                ):
                    submission["uncertain"] = False
                raise
    except (LedgerError, OSError, ValueError) as error:
        submission["error"] = str(error)
        save_json(path, submission)
        raise LedgerError(
            f"{error}\nFeedback saved in {path}. Run agent-ledger retry-feedback."
        ) from error
    path.unlink()
    print(url)


def retry_feedback(_args: Args) -> None:
    if os.environ.get("CI") == "true":
        sys.exit("agent-ledger: a CI run files nothing to the ledger.")
    failed = False
    with locked_submissions() as folder:
        for path in sorted(folder.glob("*.json")):
            try:
                deliver_submission(path, read_submission(path))
            except (LedgerError, OSError, ValueError) as error:
                print(error, file=sys.stderr)
                failed = True
    if failed:
        sys.exit(1)


def feedback(args: Args) -> None:
    session = find_session(args.as_name)
    evidence = args.evidence.strip()
    if evidence == "":
        sys.exit("agent-ledger: the evidence can't be empty.")
    if args.fit_summary:
        title, evidence = fitted(args.summary, evidence)
    else:
        title = one_line(args.summary, "summary")
    if os.environ.get("CI") == "true":
        sys.exit(
            f"agent-ledger: a CI run files nothing to the ledger. It would have filed: {title}\n{evidence}"
        )
    payload: JSON = {
        "title": title,
        "body": f"{evidence}\n\n{provenance(session)}",
        "labels": [FEEDBACK, project_label(args.project)],
    }
    with locked_submissions() as folder:
        for path in folder.glob("*.json"):
            submission = read_submission(path)
            if submission["payload"] == payload:
                deliver_submission(path, submission)
                return
        path = folder / f"{uuid4()}.json"
        submission: Submission = {
            "reporter": session.name,
            "created": datetime.now(UTC).isoformat(),
            "payload": payload,
            "uncertain": False,
            "error": "",
        }
        save_json(path, submission)
        deliver_submission(path, submission)


def show_unfiled() -> None:
    notes = sorted(UNFILED.iterdir()) if UNFILED.is_dir() else []
    for note in (note for note in notes if note.is_file()):
        when, _, rest = note.read_text().strip().partition("\n")
        title, _, error = rest.partition("\n")
        print(
            f"Not filed from this Mac: {note.name}'s feedback at {when}: {title}\n    {error}",
            file=sys.stderr,
        )
    for path in sorted((UNFILED / "submissions").glob("*.json")):
        try:
            submission = read_submission(path)
        except FileNotFoundError:
            continue
        error = submission["error"]
        print(
            f"Not filed from this Mac: {submission['reporter']}'s feedback at "
            f"{submission['created']}: {submission['payload']['title']}\n"
            f"    {error if error != '' else 'Awaiting receipt'} ({path})",
            file=sys.stderr,
        )


def words_of(body: str) -> str:
    return "\n".join(
        line
        for line in body.splitlines()
        if not line.strip().startswith(OWNER_MARKER)
        and PROVENANCE.fullmatch(line.strip()) is None
    )


def says_since(issue: JSON, text: str, since: datetime) -> bool:
    return any(
        text in words_of(str(written.get("body")))
        and datetime.fromisoformat(str(written["createdAt"])) > since
        for written in [issue, *cast("list[JSON]", issue.get("comments", []))]
    )


def mentions(issue: JSON, text: str) -> bool:
    return (
        text in str(issue.get("title"))
        or text in str(issue.get("body"))
        or any(
            text in str(comment.get("body"))
            for comment in cast("list[JSON]", issue.get("comments", []))
        )
    )


def holds(args: Args) -> None:
    issues = cast("list[JSON]", parse_json(gh(*LIST_OPEN_TEXT)))
    found = [
        issue["number"]
        for issue in issues
        if (
            mentions(issue, args.text)
            if args.since is None
            else says_since(issue, args.text, args.since)
        )
    ]
    for number in found:
        print(f"#{number}")
    if len(found) == 0:
        sys.exit(1)


def mine(item: JSON, session: Session, roles: JSON) -> bool:
    state = item.get("owner_state")
    if state == "unresolved":
        return False
    if state not in (None, "legacy", "verified"):
        raise LedgerError(f"unsupported native owner state: {state}")
    identifier = item.get("owner_session")
    harness = normalized_harness(str(item.get("owner_harness")))
    actor_harness = normalized_harness(session.harness)
    if state == "verified" and (not isinstance(identifier, str) or identifier == ""):
        raise LedgerError("verified native owner metadata has no session ID")
    if not isinstance(identifier, str) or identifier == "":
        return item.get("owner") == session.name
    if harness is None or actor_harness is None:
        return False
    current = (harness, identifier)
    visited: set[tuple[str, str]] = set()
    while current not in visited:
        if current == (actor_harness, session.id):
            return True
        visited.add(current)
        successor = owner_successor(roles, current)
        if successor is None:
            return False
        current = successor
    raise LedgerError(
        "native owner succession contains a cycle; ownership is unverified"
    )


def owner_successor(roles: JSON, identity: tuple[str, str]) -> tuple[str, str] | None:
    harness, identifier = identity
    binding = roles.get(identifier)
    row = cast("JSON", binding) if isinstance(binding, dict) else {}
    successor = row.get("successorSessionId")
    if (
        record_namespace(row) != harness
        or row.get("state") != "retired"
        or not isinstance(successor, str)
    ):
        return None
    successor_harness = normalized_harness(str(row.get("successorHarness")))
    return (successor_harness, successor) if successor_harness is not None else None


def owner_roles() -> JSON:
    if not LEADS.exists():
        raise LedgerError(
            "required native owner succession component is missing; install the existing agents tools"
        )
    result = subprocess.run(
        [str(LEADS), "roles"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise LedgerError(
            f"native owner succession lookup failed: {result.stderr.strip()}"
        )
    return read_native_record(result.stdout)


def roles_for(session: Session, items: Sequence[JSON]) -> JSON:
    return (
        owner_roles()
        if session.id != ""
        and any(
            item.get("owner_session") not in (None, "", session.id) for item in items
        )
        else {}
    )


def save_checked(number: int, at: datetime) -> None:
    CHECKED.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with CHECKED.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        save_json(CHECKED, read_json(CHECKED) | {str(number): at.isoformat()})


def mark_checked(args: Args) -> None:
    session = find_session(args.as_name)
    issue = item_history(args.number)
    item = entry(issue)
    if not bind_named_owner(args.number, issue, session) and not mine(
        item, session, roles_for(session, [item])
    ):
        owner = "no owner" if item["owner"] is None else item["owner"]
        sys.exit(
            f"agent-ledger: #{args.number} belongs to {owner}, and only its owner records its check."
        )
    save_checked(args.number, datetime.now(UTC))
    print(issue["url"])


def list_open(args: Args) -> None:
    show_unfiled()
    issues = cast("list[JSON]", parse_json(gh(*LIST_OPEN)))
    checked_times = read_json(CHECKED)
    now = datetime.now(UTC)
    wanted = {
        *(
            [PROJECT + args.project]
            if args.project is not None and args.project != ""
            else []
        ),
        *([FEEDBACK] if args.feedback else []),
    }
    stale_before = None if args.stale is None else now - timedelta(days=args.stale)
    items = [
        entry(issue) | {"checked": checked_times.get(str(issue["number"]))}
        for issue in issues
        if wanted <= set(label_names(issue))
        and (stale_before is None or last_seen(issue, checked_times) < stale_before)
    ]
    if args.mine:
        session = find_session(args.as_name)
        roles = roles_for(session, items)
        items = [item for item in items if mine(item, session, roles)]
    if args.json:
        print(json.dumps(items, indent=1))
        return
    for item in items:
        print(describe(item, now))


def parser() -> argparse.ArgumentParser:
    session = argparse.ArgumentParser(add_help=False)
    session.add_argument(
        "--as",
        dest="as_name",
        metavar="NAME",
        help="the session's name, when the command can't find it (Grok, claude -p)",
    )
    project = argparse.ArgumentParser(add_help=False)
    project.add_argument(
        "--project",
        help="the project it touches (default: this git repository's folder)",
    )
    top = argparse.ArgumentParser(
        prog="agent-ledger",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = top.add_subparsers(required=True, metavar="COMMAND")

    command = commands.add_parser(
        "claim",
        parents=[session, project],
        help="open an issue for new work owned by this session, or take over an existing one",
    )
    command.add_argument(
        "work", help="a one-line title for new work, or an issue number"
    )
    command.add_argument(
        "--check",
        action="append",
        default=[],
        metavar="WHERE",
        help=f"where its state can be checked, never this item, required for new work: {SOURCE_KINDS}",
    )
    command.set_defaults(run=claim)

    command = commands.add_parser(
        "update", parents=[session], help="add a note, and change status or owner"
    )
    command.add_argument("number", type=int)
    command.add_argument(
        "note",
        help="what changed; when waiting, what it waits on; never what a check saw (run `checked N` for that)",
    )
    command.add_argument(
        "--check",
        action="append",
        default=[],
        metavar="WHERE",
        help=f"where its state can be checked, never this item, required with --waiting or --working unless --owner carries the latest one forward: {SOURCE_KINDS}",
    )
    status = command.add_mutually_exclusive_group()
    status.add_argument(
        "--waiting",
        action="store_true",
        help="it can't move until the note's condition is met",
    )
    status.add_argument(
        "--working", dest="waiting", action="store_false", help="it's moving again"
    )
    command.add_argument(
        "--owner", metavar="NAME", help="hand the issue to this session"
    )
    command.add_argument(
        "--owner-session",
        metavar="SESSION_ID",
        help="verified native owner ID, retaining the current owner label unless --owner changes it",
    )
    command.add_argument(
        "--owner-harness",
        metavar="HARNESS",
        help="verified native namespace of --owner-session",
    )
    command.set_defaults(run=update, waiting=None)

    command = commands.add_parser(
        "checked",
        parents=[session],
        help="record on this Mac that its owner just ran the item's check and nothing changed, with no note",
    )
    command.add_argument("number", type=int)
    command.set_defaults(run=mark_checked)

    command = commands.add_parser(
        "close", parents=[session], help="close as done, or as dropped with --dropped"
    )
    command.add_argument("number", type=int)
    command.add_argument("reason", help="one line on why it's done or dropped")
    command.add_argument("--dropped", action="store_true")
    command.add_argument(
        "--fit-reason",
        action="store_true",
        help="for scripts: take a reason of any length, joined into one line",
    )
    command.set_defaults(run=close)

    command = commands.add_parser(
        "feedback",
        parents=[session, project],
        help="report something that isn't working, for Bossman to triage",
    )
    command.add_argument("summary", help="one line on what isn't working")
    command.add_argument(
        "--evidence",
        required=True,
        help="what showed it: output, a path, a run, a quote",
    )
    command.add_argument(
        "--fit-summary",
        action="store_true",
        help="for scripts: cut a summary over the limit to fit, and open the evidence with it whole",
    )
    command.set_defaults(run=feedback)

    command = commands.add_parser(
        "retry-feedback", help="retry pending feedback and recover missing receipts"
    )
    command.set_defaults(run=retry_feedback)

    command = commands.add_parser(
        "list", parents=[session], help="show open issues, newest first"
    )
    command.add_argument("--mine", action="store_true", help="only this session's")
    command.add_argument("--project", help="only this project's")
    command.add_argument("--feedback", action="store_true", help="only feedback")
    command.add_argument(
        "--stale",
        type=float,
        metavar="DAYS",
        help="only issues neither updated nor checked for DAYS",
    )
    command.add_argument("--json", action="store_true")
    command.set_defaults(run=list_open)

    command = commands.add_parser(
        "holds",
        help="print each open issue whose title, body or notes hold TEXT, such as a session id to reopen; exit 1 if none",
    )
    command.add_argument("text")
    command.add_argument(
        "--since",
        type=datetime.fromisoformat,
        metavar="TIME",
        help="count only what a body or note written after TIME says, not who signed it",
    )
    command.set_defaults(run=holds)
    return top


def main() -> None:
    args = parser().parse_args(namespace=Args())
    try:
        args.run(args)
    except LedgerError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
