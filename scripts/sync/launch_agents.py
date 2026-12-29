# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Compares a launch agent's plist with the settings launchd holds for it, as launchctl print shows them.

launchd reads a plist only when it loads it, so a job goes on with its old schedule or command until it is loaded
again, whoever changed the plist and however it reached this Mac.
"""

from __future__ import annotations

import re
from typing import cast

DEFAULT_THROTTLE_SECONDS = 10
SCHEDULES = ("StartInterval", "StartCalendarInterval", "WatchPaths")
SPAWN_TYPES = {
    "Standard": "daemon",
    "Interactive": "interactive",
    "Background": "background",
    "Adaptive": "adaptive",
}
LAUNCHD_VARIABLES = {"OSLogRateLimit", "XPC_SERVICE_NAME"}
CALENDAR = re.compile(
    r"^\t\t\tdescriptor = \{\n((?:\t{4}\"\w+\" => \d+\n)+)", re.MULTILINE
)
CALENDAR_FIELD = re.compile(r'"(\w+)" => (\d+)')
WATCHED = re.compile(r'^\t+\d+ = "(.*)"$', re.MULTILINE)
PATH_STATES = re.compile(r'"PathState" => \{\n((?:\t+".*" => (?:true|false)\n)+)')
PATH_STATE = re.compile(r'"(.*)" => (true|false)')
ENVIRONMENT = re.compile(r"^\tenvironment = \{\n(.*?)^\t\}$", re.MULTILINE | re.DOTALL)
VARIABLE = re.compile(r"^\t\t(\w+) => (.*)$", re.MULTILINE)
OPEN_FILES = re.compile(r"^\t\tmaxfiles \(soft\) => (\d+)$", re.MULTILINE)
UNDERSTOOD = {
    "Label",
    "ProgramArguments",
    "Program",
    "StandardOutPath",
    "StandardErrorPath",
    "ThrottleInterval",
    "RunAtLoad",
    "KeepAlive",
    "ProcessType",
    "EnvironmentVariables",
    "SoftResourceLimits",
    *SCHEDULES,
}


def runs_on_a_schedule(job: dict[str, object]) -> bool:
    return job.get("KeepAlive") is not True and any(key in job for key in SCHEDULES)


def held_line(printed: str, name: str) -> str | None:
    found = re.search(rf"^\t{name} = (.*)$", printed, re.MULTILINE)
    return None if found is None else found.group(1)


def text(value: object) -> str | None:
    return None if value is None else str(value)


def calendars(value: object) -> list[dict[str, int]]:
    entries = cast("list[object]", value) if isinstance(value, list) else [value]
    return [cast("dict[str, int]", entry) for entry in entries if entry is not None]


def in_order(entries: list[dict[str, int]]) -> list[list[tuple[str, int]]]:
    return sorted(sorted(entry.items()) for entry in entries)


def held_calendars(printed: str) -> list[dict[str, int]]:
    return [
        {
            field.group(1): int(field.group(2))
            for field in CALENDAR_FIELD.finditer(block.group(1))
        }
        for block in CALENDAR.finditer(printed)
    ]


def held_path_states(printed: str) -> dict[str, bool]:
    block = PATH_STATES.search(printed)
    states = "" if block is None else block.group(1)
    return {
        state.group(1): state.group(2) == "true"
        for state in PATH_STATE.finditer(states)
    }


def held_environment(printed: str) -> dict[str, str]:
    block = ENVIRONMENT.search(printed)
    variables = "" if block is None else block.group(1)
    held = {
        variable.group(1): variable.group(2)
        for variable in VARIABLE.finditer(variables)
    }
    return {name: held[name] for name in held.keys() - LAUNCHD_VARIABLES}


def held_limits(printed: str) -> dict[str, int]:
    files = OPEN_FILES.search(printed)
    return {} if files is None else {"NumberOfFiles": int(files.group(1))}


def arguments_block(job: dict[str, object]) -> str:
    listed = job.get("ProgramArguments")
    words = cast("list[object]", listed) if isinstance(listed, list) else []
    return "\targuments = {\n" + "".join(f"\t\t{word}\n" for word in words) + "\t}\n"


def outdated(job: dict[str, object], printed: str) -> list[str]:
    unknown = sorted(job.keys() - UNDERSTOOD)
    kept = job.get("KeepAlive", False)
    conditions = cast("dict[str, object]", kept) if isinstance(kept, dict) else {}
    unknown += [
        f"KeepAlive {name}" for name in sorted(conditions.keys() - {"PathState"})
    ]
    limits = cast("dict[str, int]", job.get("SoftResourceLimits", {}))
    unknown += [
        f"SoftResourceLimits {name}"
        for name in sorted(limits.keys() - {"NumberOfFiles"})
    ]
    if len(unknown) > 0:
        raise ValueError(
            f"launch_agents.py can't tell whether launchd holds the plist's {', '.join(unknown)}"
        )
    program = text(job.get("Program"))
    interval = job.get("StartInterval")
    spawned = held_line(printed, "spawn type")
    properties = held_line(printed, "properties")
    held = set() if properties is None else set(properties.split(" | "))
    environment = cast("dict[str, str]", job.get("EnvironmentVariables", {}))
    same = {
        "ProgramArguments": "ProgramArguments" not in job
        or arguments_block(job) in printed,
        "Program": program is None or held_line(printed, "program") == program,
        "StandardOutPath": held_line(printed, "stdout path")
        == text(job.get("StandardOutPath")),
        "StandardErrorPath": held_line(printed, "stderr path")
        == text(job.get("StandardErrorPath")),
        "ThrottleInterval": held_line(printed, "minimum runtime")
        == str(job.get("ThrottleInterval", DEFAULT_THROTTLE_SECONDS)),
        "StartInterval": held_line(printed, "run interval")
        == (None if interval is None else f"{interval} seconds"),
        "RunAtLoad": ("runatload" in held) == (job.get("RunAtLoad") is True),
        "KeepAlive": ("keepalive" in held) == (kept is True)
        and held_path_states(printed) == conditions.get("PathState", {}),
        "ProcessType": spawned is not None
        and spawned.split()[0] == SPAWN_TYPES[str(job.get("ProcessType", "Standard"))],
        "EnvironmentVariables": held_environment(printed) == environment,
        "SoftResourceLimits": held_limits(printed) == limits,
        "StartCalendarInterval": in_order(held_calendars(printed))
        == in_order(calendars(job.get("StartCalendarInterval"))),
        "WatchPaths": cast("list[str]", WATCHED.findall(printed))
        == job.get("WatchPaths", []),
    }
    return [key for key, matches in same.items() if not matches]
