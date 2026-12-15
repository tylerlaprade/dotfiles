#!/opt/homebrew/bin/python3
"""Usage: probe-purge FOLDER...

Deletes a throwaway probe's Claude Code data: the transcripts of the sessions
started in FOLDER, their task lists, debug logs and file history, FOLDER's
project entry in ~/.claude.json and the prompts typed there. It runs claude
purge for that, which on its own also deletes the project entry of the git repo
around a folder and the transcripts of every project under it. So FOLDER must
sit in a temporary folder, outside every git repo but its own, and claude
purge's own plan must name nothing but FOLDER's data; otherwise probe-purge
deletes nothing and says why.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

USAGE_ERROR = 2
FAILED = 1
TEMPORARY_ROOTS = (Path(tempfile.gettempdir()).resolve(), Path("/private/tmp"))
NOTHING_FOUND = "No Claude Code project data found"
PLAN_ITEM = re.compile(r"^  (\w+):\s+(.+)\n\s+(.+)$", re.MULTILINE)
PLAN_COUNT = re.compile(r"^Dry run: (\d+) item\(s\) would be deleted\.$", re.MULTILINE)
PURGED = re.compile(r"^Purged .*$", re.MULTILINE)
SESSION_DATA = re.compile(
    r"^(tasks|file edit history|debug log) for session [0-9a-f-]+$"
)
TRANSCRIPTS = re.compile(r"^project transcripts \(\.jsonl\)")
CONNECTOR_FILES = "files saved from connectors"
PROJECT_ENTRY = re.compile(r'^projects\["(.*)"\]$')
parse_json: Callable[[str], object] = json.loads


class PurgeError(Exception):
    pass


def project_slug(folder: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def enclosing_repo(folder: Path) -> Path | None:
    return next(
        (parent for parent in folder.parents if (parent / ".git").exists()), None
    )


def projects_under(folder: Path) -> list[Path]:
    try:
        config = parse_json((Path.home() / ".claude.json").read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise PurgeError(
            f"could not read ~/.claude.json to find projects under {folder}: {error}"
        ) from error
    projects = (
        cast("dict[str, object]", config).get("projects")
        if isinstance(config, dict)
        else None
    )
    keys = cast("dict[str, object]", projects) if isinstance(projects, dict) else {}
    return [
        Path(key)
        for key in keys
        if Path(key).is_relative_to(folder) and Path(key) != folder
    ]


def run_purge(*arguments: str) -> str:
    result = subprocess.run(
        ["claude", "purge", *arguments],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode != 0 and NOTHING_FOUND not in output:
        raise PurgeError(
            f"claude purge {' '.join(arguments)} failed with status {result.returncode}:\n{output}"
        )
    return output


def check_place(folder: Path) -> None:
    if not any(
        folder.is_relative_to(root) and folder != root for root in TEMPORARY_ROOTS
    ):
        roots = " or ".join(str(root) for root in TEMPORARY_ROOTS)
        raise PurgeError(
            f"{folder} is not inside {roots}. A probe starts in an empty scratch folder there, and any other folder may hold real sessions."
        )
    repo = enclosing_repo(folder)
    if repo is not None:
        transcripts = Path.home() / ".claude" / "projects" / project_slug(folder)
        raise PurgeError(
            f"{folder} is inside the git repo {repo}, and claude purge would delete that repo's project entry (trust, allowed tools, MCP servers) with it. Delete only the probe's transcripts instead: {transcripts}"
        )


def is_own_data(folder: Path, kind: str, target: str, reason: str) -> bool:
    claude_home = Path.home() / ".claude"
    entry = PROJECT_ENTRY.match(target)
    match kind:
        case "dir" if TRANSCRIPTS.match(reason) is not None:
            return Path(target) == claude_home / "projects" / project_slug(folder)
        case "dir" if reason == CONNECTOR_FILES:
            return len(projects_under(folder)) == 0
        case "dir" | "file":
            return SESSION_DATA.match(reason) is not None
        case "config":
            return entry is not None and Path(entry.group(1)) == folder
        case "filter":
            return Path(target) == claude_home / "history.jsonl"
        case _:
            return False


def check_plan(folder: Path, plan: str) -> None:
    items = list(PLAN_ITEM.finditer(plan))
    count = PLAN_COUNT.search(plan)
    if count is None or int(count.group(1)) != len(items):
        raise PurgeError(f"could not read claude purge's plan for {folder}:\n{plan}")
    for item in items:
        kind: str = item.group(1)
        target: str = item.group(2)
        reason: str = item.group(3)
        if not is_own_data(folder, kind, target, reason):
            raise PurgeError(
                f"claude purge would also delete {target} ({reason}), which is not {folder}'s own data."
            )


def purge(folder: Path) -> None:
    check_place(folder)
    plan = run_purge("--dry-run", str(folder))
    if NOTHING_FOUND in plan:
        print(f"probe-purge: nothing to purge for {folder}")
        return
    check_plan(folder, plan)
    output = run_purge("--yes", str(folder))
    purged = PURGED.search(output)
    if purged is None:
        raise PurgeError(f"claude purge reported no purge for {folder}:\n{output}")
    print(f"probe-purge: {purged.group(0)}")


def main() -> None:
    folders = sys.argv[1:]
    if len(folders) == 0 or any(folder.startswith("-") for folder in folders):
        print(__doc__, file=sys.stderr)
        sys.exit(USAGE_ERROR)
    failed = False
    for folder in folders:
        try:
            purge(Path(folder).expanduser().resolve())
        except PurgeError as error:
            print(f"probe-purge: {error}", file=sys.stderr)
            failed = True
    sys.exit(FAILED if failed else 0)


if __name__ == "__main__":
    main()
