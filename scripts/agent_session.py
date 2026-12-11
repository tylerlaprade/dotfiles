"""Which agent session a command runs under: its harness, id, name and folder, read from the harness's own records.

Supported harnesses mark shell commands with verified native variables. Antigravity has no verified shell marker;
its hook conversationId is a separate native identity. One harness can start another, as when a Claude
session runs `codex exec`, so a command can carry several marks; the session it runs under is that of the nearest
harness among its ancestors. A mark that holds the harness's pid names that ancestor directly; any other mark first
appears below the harness that set it, so the ancestor whose own environment lacks it is that harness. The next
harness up started the session, and a session started inside another works for that session's lead.

Grok's hooks can carry GROK_SESSION_ID, but its native Bash mode was observed without that mark. An unmarked
native process uses its unique session-guard PID/start registration; missing or ambiguous registration stays unknown.
"""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, assert_never, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

type JSON = dict[str, object]

HOME = Path.home()
CLAUDE_SESSIONS = HOME / ".claude" / "sessions"
CODEX_THREADS = HOME / ".codex" / "session_index.jsonl"
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
NATIVE_SESSIONS = HOME / ".local/state/agents/codex-relief/sessions.json"
AGENTS_LIB = HOME / ".local/share/agents/current/lib"

CTL_KERN = 1
KERN_PROCARGS2 = 49
PROC_PIDTBSDINFO = 3
BSD_INFO_SIZE = 136
BSD_INFO_PID = slice(12, 16)
BSD_INFO_PARENT = slice(16, 20)
BSD_INFO_STARTED_SECONDS = slice(120, 128)
BSD_INFO_STARTED_MICROSECONDS = slice(128, 136)
CS_OPS_STATUS = 0
CS_OPS_IDENTITY = 11
SIGNING_HEADER_BYTES = 8
SIGNING_IDENTITY_BYTES = 1024
LIBC = ctypes.CDLL(None, use_errno=True)
sysctl = cast("Callable[[object, int, object, object, object, int], int]", LIBC.sysctl)
proc_pidinfo = cast("Callable[[int, int, int, object, int], int]", LIBC.proc_pidinfo)
proc_pidpath = cast("Callable[[int, object, int], int]", LIBC.proc_pidpath)
csops = cast("Callable[[int, int, object, int], int]", LIBC.csops)


class SessionError(Exception):
    pass


@dataclass(frozen=True)
class Session:
    harness: str
    id: str
    name: str
    folder: str
    started_by: Session | None = None


class Harness(Enum):
    CLAUDE = ("Claude Code", "CLAUDE_PID")
    CODEX = ("Codex", "CODEX_THREAD_ID")
    GROK = ("Grok", "GROK_SESSION_ID")
    OPENCODE = ("OpenCode", "OPENCODE_SESSION_ID")
    ANTIGRAVITY = ("Antigravity", None)
    MUSE = ("Muse Code", "MUSE_SESSION_ID")

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def mark(self) -> str | None:
        return self.value[1]


MARKED_WITH_PID = frozenset((Harness.CLAUDE,))
OPENCODE_SESSION = "OPENCODE_SESSION_ID"


@dataclass(frozen=True)
class Ancestor:
    pid: int
    environment: frozenset[str] | None


def process_info(pid: int) -> bytes | None:
    info = ctypes.create_string_buffer(BSD_INFO_SIZE)
    if proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, info, BSD_INFO_SIZE) != BSD_INFO_SIZE:
        return None
    return info.raw


def parent_of(pid: int) -> int:
    info = process_info(pid)
    return 0 if info is None else int.from_bytes(info[BSD_INFO_PARENT], sys.byteorder)


def process_stamp(pid: int) -> JSON | None:
    info = process_info(pid)
    if info is None:
        return None
    return {
        "pid": int.from_bytes(info[BSD_INFO_PID], sys.byteorder),
        "parentPid": int.from_bytes(info[BSD_INFO_PARENT], sys.byteorder),
        "startedAtSeconds": int.from_bytes(
            info[BSD_INFO_STARTED_SECONDS], sys.byteorder
        ),
        "startedAtMicroseconds": int.from_bytes(
            info[BSD_INFO_STARTED_MICROSECONDS], sys.byteorder
        ),
    }


def signing_evidence(pid: int) -> JSON:
    flags = ctypes.c_uint32()
    result = csops(pid, CS_OPS_STATUS, ctypes.byref(flags), ctypes.sizeof(flags))
    error = ctypes.get_errno()
    status: JSON = {
        "result": result,
        "errno": error if result != 0 else None,
        "flags": flags.value if result == 0 else None,
    }
    if result != 0:
        return {"status": status, "identity": None}
    identity = ctypes.create_string_buffer(SIGNING_IDENTITY_BYTES)
    result = csops(pid, CS_OPS_IDENTITY, identity, len(identity))
    error = ctypes.get_errno()
    signed: JSON = {"result": result, "errno": error if result != 0 else None}
    if result == 0:
        raw = identity.raw
        length = int.from_bytes(raw[4:SIGNING_HEADER_BYTES], "big")
        bounded = raw[:4] == b"\0" * 4 and SIGNING_HEADER_BYTES < length <= len(raw)
        value = raw[SIGNING_HEADER_BYTES:length] if bounded else b""
        valid = bounded and value.endswith(b"\0") and b"\0" not in value[:-1]
        signed.update(
            headerHex=raw[:SIGNING_HEADER_BYTES].hex(),
            validFormat=valid,
            valueHex=value.hex() if bounded else None,
            value=value[:-1].decode(errors="backslashreplace") if valid else None,
        )
    return {"status": status, "identity": signed}


def unreadable_hook_diagnostic(pid: int, path_errno: int) -> JSON:
    before = process_stamp(pid)
    signing = signing_evidence(pid)
    after = process_stamp(pid)
    return {
        "scope": "Diagnostic only; unreadable executable remains refused",
        "pid": pid,
        "procPidpathErrno": path_errno,
        "before": before,
        "after": after,
        "stableProcess": before is not None
        and before == after
        and before["pid"] == pid,
        "codeSigning": signing,
    }


def environment_names(pid: int) -> frozenset[str] | None:
    request = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(os.sysconf("SC_ARG_MAX"))
    arguments = ctypes.create_string_buffer(size.value)
    if sysctl(request, len(request), arguments, ctypes.byref(size), None, 0) != 0:
        return None
    raw = arguments.raw[: size.value]
    count = int.from_bytes(raw[:4], sys.byteorder)
    _path, _, rest = raw[4:].partition(b"\0")
    words = rest.lstrip(b"\0").split(b"\0")[count:]
    names: set[str] = set()
    for word in words:
        if word == b"":
            break
        names.add(word.partition(b"=")[0].decode(errors="replace"))
    return frozenset(names)


def ancestors() -> Iterator[Ancestor]:
    pid = os.getppid()
    while pid > 1:
        yield Ancestor(pid, environment_names(pid))
        pid = parent_of(pid)


def program_of(pid: int) -> str | None:
    buffer = ctypes.create_string_buffer(4096)
    ctypes.set_errno(0)
    length = proc_pidpath(pid, buffer, len(buffer))
    return (
        ctypes.string_at(buffer, length).rstrip(b"\0").decode(errors="replace")
        if length > 0
        else None
    )


def native_program(program: str) -> Harness | None:
    path = Path(program)
    named = {
        "claude": Harness.CLAUDE,
        "codex": Harness.CODEX,
        "grok": Harness.GROK,
        "agy": Harness.ANTIGRAVITY,
        "opencode": Harness.OPENCODE,
        "muse": Harness.MUSE,
    }
    found = named.get(path.name)
    if found is not None:
        return found
    if "/claude/versions/" in program:
        return Harness.CLAUDE
    if path.parent == HOME / ".grok/downloads" and path.name.startswith("grok-"):
        return Harness.GROK
    return None


def normalized_harness(value: str) -> str | None:
    return next(
        (
            harness.name.lower()
            for harness in Harness
            if value.casefold() in {harness.name.lower(), harness.label.casefold()}
        ),
        None,
    )


def hook_harness(lineage: Callable[[], Iterator[Ancestor]] = ancestors) -> str:
    for ancestor in lineage():
        program = program_of(ancestor.pid)
        if program is None:
            path_errno = ctypes.get_errno()
            diagnostic = unreadable_hook_diagnostic(ancestor.pid, path_errno)
            raise SessionError(
                "The native hook emitter's executable is unreadable; diagnostic="
                + json.dumps(diagnostic, sort_keys=True)
            )
        harness = native_program(program)
        if harness is not None:
            return harness.name.lower()
    raise SessionError("The native hook emitter's harness is unknown")


class RecoveryRecords(Protocol):
    def recovery_process(self, tool: str, pid: int) -> JSON | None: ...


def recovered_process(harness: Harness, pid: int) -> Session:
    if not (AGENTS_LIB / "runtime_sessions.py").is_file():
        raise SessionError("required native process identity provider is missing")
    sys.path.insert(0, str(AGENTS_LIB))
    provider = cast("RecoveryRecords", importlib.import_module("runtime_sessions"))
    wire = {
        Harness.CLAUDE: "claude",
        Harness.CODEX: "codex",
        Harness.GROK: "grok",
        Harness.ANTIGRAVITY: "antigravity",
        Harness.OPENCODE: "opencode",
        Harness.MUSE: "muse",
    }
    try:
        record = provider.recovery_process(wire[harness], pid)
    except (OSError, ValueError, TypeError) as error:
        raise SessionError(
            f"native process identity is ambiguous/unreadable: {error}"
        ) from error
    if record is None:
        raise SessionError(
            f"agent process {pid} ({harness.label}) has no exact native session record; it is not a human caller"
        )
    identifier = record.get("session_id")
    if not isinstance(identifier, str) or identifier == "":
        raise SessionError("native process record has no exact session ID")
    folder = record.get("directory")
    named = native_session_name(identifier)
    return Session(
        harness.label,
        identifier,
        named if named != "" else text(record.get("session_name")),
        folder if isinstance(folder, str) else "",
    )


def nearest_unmarked(
    environ: Mapping[str, str], lineage: tuple[Ancestor, ...]
) -> Session | None:
    marked = {
        harness
        for harness in Harness
        if harness.mark is not None and environ.get(harness.mark, "") != ""
    }
    for ancestor in lineage:
        program = program_of(ancestor.pid)
        if program is None:
            continue
        harness = native_program(program)
        if harness is None:
            continue
        return None if harness in marked else recovered_process(harness, ancestor.pid)
    return None


def reject_unmarked_agent(lineage: Callable[[], Iterator[Ancestor]]) -> None:
    for ancestor in lineage():
        program = program_of(ancestor.pid)
        if program is None:
            raise SessionError(
                f"process {ancestor.pid}'s native origin is unreadable, so human authority is unverified"
            )
        if native_program(program) is not None:
            raise SessionError(
                f"agent process {ancestor.pid} ({Path(program).name}) has no exact native session marker; it is not a human caller"
            )


def set_this(ancestor: Ancestor, harness: Harness, environ: Mapping[str, str]) -> bool:
    mark = harness.mark
    if mark is None:
        return False
    if harness in MARKED_WITH_PID:
        return environ[mark] == str(ancestor.pid)
    return ancestor.environment is not None and mark not in ancestor.environment


def harness_chain(
    environ: Mapping[str, str], lineage: Callable[[], Iterator[Ancestor]] = ancestors
) -> list[Harness]:
    """The harnesses whose marks this process carries, nearest first, so each one after the first started the one before."""
    marked = [
        harness
        for harness in Harness
        if (mark := harness.mark) is not None and environ.get(mark, "") != ""
    ]
    if len(marked) <= 1:
        return marked
    chain: list[Harness] = []
    for ancestor in lineage():
        unplaced = [harness for harness in marked if harness not in chain]
        match [harness for harness in unplaced if set_this(ancestor, harness, environ)]:
            case []:
                continue
            case [harness]:
                chain.append(harness)
            case found:
                names = ", ".join(harness.label for harness in found)
                raise SessionError(
                    f"process {ancestor.pid} set the marks of {names} at once"
                )
        if len(chain) == len(marked):
            break
    if chain == []:
        names = ", ".join(harness.label for harness in marked)
        raise SessionError(f"marked by {names}, and no ancestor set any of their marks")
    unplaced = [harness for harness in marked if harness not in chain]
    # A harness can start a chain without being among the command's ancestors, as when a daemon or a reparented
    # process runs the command; its mark can only have arrived by inheritance, so it still started the chain.
    # Two such marks can't be ordered.
    return chain + unplaced if len(unplaced) == 1 else chain


def read_json(path: Path) -> JSON:
    try:
        value = cast("object", json.loads(path.read_text()))
    except OSError, ValueError:
        return {}
    return cast("JSON", value) if isinstance(value, dict) else {}


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def codex_thread_name(thread: str, index: Path) -> str:
    try:
        lines = index.read_text().splitlines()
    except OSError:
        return ""
    name = ""
    for line in lines:
        try:
            row = cast("object", json.loads(line))
        except ValueError:
            continue
        if isinstance(row, dict) and cast("JSON", row).get("id") == thread:
            name = text(cast("JSON", row).get("thread_name"))
    return name


def native_session_name(session: str) -> str:
    records = read_json(NATIVE_SESSIONS).get("records")
    if not isinstance(records, dict):
        return ""
    record = cast("JSON", records).get(session)
    if not isinstance(record, dict) or cast("JSON", record).get("sessionId") != session:
        return ""
    return text(cast("JSON", record).get("name"))


def opencode_title(session: str, database: Path) -> str:
    try:
        with closing(
            sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
        ) as connection:
            tables = {
                row[0]
                for row in cast(
                    "list[tuple[str]]",
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('session_v2','session')"
                    ).fetchall(),
                )
            }
            for table, query in (
                ("session_v2", "SELECT title FROM session_v2 WHERE id=?"),
                ("session", "SELECT title FROM session WHERE id=?"),
            ):
                if table not in tables:
                    continue
                row = cast(
                    "tuple[object]|None",
                    connection.execute(query, (session,)).fetchone(),
                )
                if row is not None:
                    return text(row[0])
    except sqlite3.Error:
        return ""
    return ""


def session_of(
    harness: Harness,
    environ: Mapping[str, str],
    claude_sessions: Path,
    codex_threads: Path,
    opencode_db: Path,
) -> Session:
    folder = str(Path.cwd())
    mark = harness.mark
    if mark is None:
        raise SessionError(
            f"{harness.label} has no verified native shell session marker"
        )
    match harness:
        case Harness.CLAUDE:
            record = read_json(claude_sessions / f"{environ[mark]}.json")
            started_in = text(record.get("cwd"))
            return Session(
                harness.label,
                text(record.get("sessionId")),
                text(record.get("name")),
                folder if started_in == "" else started_in,
            )
        case Harness.CODEX:
            thread = environ[mark]
            named = native_session_name(thread)
            return Session(
                harness.label,
                thread,
                named if named != "" else codex_thread_name(thread, codex_threads),
                folder,
            )
        case Harness.OPENCODE:
            session = environ.get(OPENCODE_SESSION, "")
            return Session(
                harness.label, session, opencode_title(session, opencode_db), folder
            )
        case Harness.GROK | Harness.ANTIGRAVITY | Harness.MUSE:
            session = environ[mark]
            return Session(harness.label, session, native_session_name(session), folder)
        case _:
            assert_never(harness)


def current_session(
    environ: Mapping[str, str] = os.environ,
    lineage: Callable[[], Iterator[Ancestor]] = ancestors,
    claude_sessions: Path = CLAUDE_SESSIONS,
    codex_threads: Path = CODEX_THREADS,
    opencode_db: Path = OPENCODE_DB,
) -> Session | None:
    """The session of the nearest harness, with the session of the harness that started it, if one did."""
    observed = tuple(lineage())
    recovered = nearest_unmarked(environ, observed)
    chain = harness_chain(environ, lambda: iter(observed))
    sessions = ([recovered] if recovered is not None else []) + [
        session_of(harness, environ, claude_sessions, codex_threads, opencode_db)
        for harness in chain[: 1 if recovered is not None else 2]
    ]
    if sessions == []:
        reject_unmarked_agent(lambda: iter(observed))
        return None
    nearest, *starters = sessions
    return nearest if starters == [] else replace(nearest, started_by=starters[0])


def main() -> int:
    try:
        if sys.argv[1:] == ["--hook-harness"]:
            print(hook_harness())
            return 0
        if sys.argv[1:] == ["--identity-marks"]:
            print(
                json.dumps({harness.name.lower(): harness.mark for harness in Harness})
            )
            return 0
        if sys.argv[1:] != []:
            print(
                "usage: agent_session.py [--hook-harness|--identity-marks]",
                file=sys.stderr,
            )
            return 2
        actor = current_session()
    except SessionError as error:
        print(f"agent identity: {error}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {}
            if actor is None
            else {
                "id": actor.id,
                "name": actor.name,
                "harness": actor.harness,
                "harnessWire": normalized_harness(actor.harness),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
