#!/opt/homebrew/bin/python3
from __future__ import annotations

import json
import plistlib
import re
import shutil
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

import codex_app_server
import threeway

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

type KeyPath = tuple[str, ...]

SETTINGS_PATH = Path(__file__).absolute().parents[1] / "setup" / "codex-settings.json"
BASE_NAME = "codex-settings"
FIRST_BACKUP = threeway.BASE_DIR / "codex-config-before-first-sync.toml"

RECORDS_CODEX_KEEPS: tuple[KeyPath, ...] = (
    ("projects",),
    ("hooks", "state"),
    ("notice", "external_config_migration_prompts"),
    ("notice", "model_migrations"),
    ("tui", "model_availability_nux"),
    ("tui", "recap_2026_seen"),
    ("tui", "screen_reader_detection_done"),
    ("desktop", "open-in-target-preferences", "perPath"),
)
THIS_MACS_HARDWARE: tuple[KeyPath, ...] = (("audio",),)
HARDWARE_ID_SUFFIX = "DeviceId"
MODEL_PICKED_ON_THIS_MAC: tuple[KeyPath, ...] = (("model",),)
KEYS_CODEX_REFUSES_TO_WRITE: tuple[KeyPath, ...] = (("profile",), ("profiles",))
LEFT_OUT = (
    RECORDS_CODEX_KEEPS
    + THIS_MACS_HARDWARE
    + MODEL_PICKED_ON_THIS_MAC
    + KEYS_CODEX_REFUSES_TO_WRITE
)
FILES_THE_APPS_INSTALL = re.compile(
    r"/\.codex/\.tmp/|/\.cache/codex-runtimes/|(?:ChatGPT|Codex[^/]*)\.app/"
)

TABLES_OF_SECRETS = {"env", "headers", "http_headers"}
SHELL_VARIABLES: KeyPath = ("shell_environment_policy", "set")
SECRET_NAME = re.compile(
    r"(?:token|secret|passw|credential|api[_-]?key)(?!.*_(?:env_vars?|file|store|url)$)",
    re.IGNORECASE,
)
SECRET_FLAG = re.compile(
    r"(?<!\S)--?[\w-]*(?:token|secret|passw|api[_-]?key)[\w-]*[ =]\S", re.IGNORECASE
)
SECRET_VALUE = re.compile(
    r"""(?<![A-Za-z0-9])(?:sk-|gh[opsu]_|github_pat_|xox[a-z]-|AKIA|eyJ)[\w-]{8}
    | \b[Bb]earer\s+\S
    | ://[^/\s:@]+:[^/\s@]+@
    | (?i:token|secret|passw\w*|api[_-]?key|sig)=\S
    | (?<!\w)(?=[A-Za-z_]*[0-9])(?=[0-9_]*[A-Za-z])\w{32}""",
    re.VERBOSE,
)

BARE_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")
SEGMENT = re.compile(r'"((?:[^"\\]|\\.)*)"|([^."]+)', re.DOTALL)


def key_for(path: KeyPath) -> str:
    return ".".join(
        name
        if BARE_SEGMENT.fullmatch(name) is not None
        else '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
        for name in path
    )


def path_of(key: str) -> KeyPath:
    return tuple(
        bare if quoted is None else re.sub(r"\\(.)", r"\1", quoted, flags=re.DOTALL)
        for quoted, bare in (match.groups() for match in SEGMENT.finditer(key))
    )


def flattened(
    table: Mapping[str, threeway.JSONValue], parents: KeyPath = ()
) -> threeway.JSONObject:
    settings: threeway.JSONObject = {}
    for name, value in table.items():
        path = (*parents, name)
        if isinstance(value, dict):
            settings |= flattened(value, path)
        else:
            settings[key_for(path)] = value
    return settings


def read_live(config: Path) -> threeway.JSONObject:
    return flattened(tomllib.loads(config.read_text())) if config.exists() else {}


def within(path: KeyPath, parents: Iterable[KeyPath]) -> bool:
    return any(path[: len(parent)] == parent for parent in parents)


def holds_secret(path: KeyPath, value: threeway.JSONValue) -> bool:
    if within(path, (SHELL_VARIABLES,)) or not TABLES_OF_SECRETS.isdisjoint(path[:-1]):
        return True
    if isinstance(value, dict):
        return any(
            holds_secret((*path, name), nested) for name, nested in value.items()
        )
    if isinstance(value, list):
        words = " ".join(item for item in value if isinstance(item, str))
        return SECRET_FLAG.search(words) is not None or any(
            holds_secret(path, item) for item in value
        )
    return isinstance(value, str) and (
        SECRET_NAME.search(path[-1]) is not None
        or SECRET_VALUE.search(value) is not None
    )


def stays_here(settings: threeway.JSONObject) -> set[str]:
    app_entries = {
        path_of(key)[:2]
        for key, value in settings.items()
        if FILES_THE_APPS_INSTALL.search(json.dumps(value)) is not None
    }
    return {
        key
        for key, value in settings.items()
        if path_of(key)[:2] in app_entries
        or within(path_of(key), LEFT_OUT)
        or path_of(key)[-1].endswith(HARDWARE_ID_SUFFIX)
        or holds_secret(path_of(key), value)
    }


def turned_on_by_an_app(
    key: str, value: threeway.JSONValue, app_marketplaces: set[str]
) -> bool:
    match path_of(key):
        case ("plugins", plugin, "enabled"):
            return value is True and plugin.rpartition("@")[2] in app_marketplaces
        case _:
            return False


def without(settings: threeway.JSONObject, keys: set[str]) -> threeway.JSONObject:
    return {key: value for key, value in settings.items() if key not in keys}


def removed_servers(removals: Iterable[str], kept: Iterable[KeyPath]) -> set[KeyPath]:
    servers = {path_of(key)[:2] for key in removals if path_of(key)[0] == "mcp_servers"}
    return servers - {path[:2] for path in kept}


def edits_for(
    local: threeway.JSONObject,
    own: set[str],
    updates: threeway.JSONObject,
    removals: list[str],
) -> list[codex_app_server.JSON]:
    removed = set(removals)
    carried = [path_of(key) for key in (local.keys() | updates.keys()) - removed - own]
    servers = removed_servers(removals, carried)
    kept = carried + [path_of(key) for key in own if path_of(key)[:2] not in servers]
    cleared = {
        next(
            (
                path[:length]
                for length in range(1, len(path))
                if not any(other[:length] == path[:length] for other in kept)
            ),
            path,
        )
        for path in map(path_of, removals)
    }
    changes: list[tuple[str, threeway.JSONValue]] = [
        (key_for(path), None) for path in sorted(cleared)
    ]
    return [
        {"keyPath": key, "value": value, "mergeStrategy": "replace"}
        for key, value in [*changes, *sorted(updates.items(), key=lambda item: item[0])]
    ]


def write(
    config: Path,
    local: threeway.JSONObject,
    edits: list[codex_app_server.JSON],
    expected: threeway.JSONObject,
) -> str | None:
    if config.exists() and not FIRST_BACKUP.exists():
        FIRST_BACKUP.parent.mkdir(parents=True, exist_ok=True)
        _ = shutil.copy2(config, FIRST_BACKUP)
    try:
        with codex_app_server.connected() as server:
            version = server.user_config_version()
            if read_live(config) != local:
                return "Codex changed its settings while they were being synced"
            before = threeway.contents(config)
            threeway.backup_setting(
                "codex",
                str(config),
                "config.toml",
                before if before is not None else threeway.ABSENT,
                expected,
            )
            server.write_user_config(edits, version)
    except codex_app_server.AppServerError as error:
        return str(error)
    return None


def apply_worker_policy(
    local: threeway.JSONObject,
    recorded: threeway.Sides[threeway.JSONValue] | None,
    targets: threeway.Sides[threeway.JSONValue],
) -> None:
    key = "auto_review.policy"
    if key in targets.repo:
        return
    if key in local and (
        recorded is None or key in recorded.repo or recorded.live.get(key) != local[key]
    ):
        return
    deadline = SETTINGS_PATH.with_name("codex-worker-until")
    if deadline.exists() and time.time() < int(deadline.read_text()):
        profile = read_live(SETTINGS_PATH.with_name("codex-worker.config.toml"))
        policy = profile[key]
        if not isinstance(policy, str) or "## Worker additions" not in policy:
            raise ValueError("Invalid Codex worker policy")
        if policy.partition("## Worker additions")[2].strip() != "":
            targets.live[key] = policy
            return
    _ = targets.live.pop(key, None)


def resolve_policy_shape(
    target: threeway.JSONObject, previous: threeway.JSONObject
) -> None:
    key = "approval_policy"
    nested = [name for name in target if name.startswith(f"{key}.")]
    if key not in target or len(nested) == 0:
        return
    if key in previous:
        del target[key]
    else:
        for child in nested:
            del target[child]


def sync(config: Path) -> list[str]:
    local = read_live(config)
    own = stays_here(local)
    carried = without(local, own)
    app_marketplaces = {
        path_of(key)[1] for key in own if path_of(key)[0] == "marketplaces"
    }
    repo_file = threeway.read_json_object(SETTINGS_PATH)
    in_repo: threeway.JSONObject = {} if repo_file is None else repo_file
    shared = without(in_repo, stays_here(in_repo))
    recorded = threeway.load_base(BASE_NAME)
    base = (
        None
        if recorded is None
        else threeway.Sides(without(recorded.live, own), without(recorded.repo, own))
    )
    targets = threeway.merge(
        base,
        carried,
        without(shared, own),
        can_remove=config.is_file() and repo_file is not None,
    )
    resolve_policy_shape(targets.live, carried)
    resolve_policy_shape(targets.repo, shared)
    apply_worker_policy(local, recorded, targets)
    to_share = {
        key: value
        for key, value in targets.repo.items()
        if key in shared or not turned_on_by_an_app(key, value, app_marketplaces)
    }

    updates, removals = threeway.changes(carried, targets.live)
    refusal: str | None = None
    landed = local
    if len(updates) > 0 or len(removals) > 0:
        expected = without(local, set(removals)) | updates
        refusal = write(
            config, local, edits_for(local, own, updates, removals), expected
        )
        landed = read_live(config)
    missed = [key for key, value in updates.items() if landed.get(key) != value]
    missed += [key for key in removals if key in landed]
    threeway.log_applied(
        BASE_NAME,
        "Codex",
        {key: value for key, value in updates.items() if key not in missed},
        [key for key in removals if key not in missed],
    )

    to_repo = to_share | {key: shared[key] for key in own if key in shared}
    if to_repo != in_repo:
        threeway.write_json(SETTINGS_PATH, to_repo, sort_keys=True)

    agreed = threeway.Sides(targets.live, to_share).landed(carried, missed)
    if recorded is not None:
        for key in own:
            if key in recorded.live:
                agreed.live[key] = recorded.live[key]
            if key in recorded.repo:
                agreed.repo[key] = recorded.repo[key]
    threeway.save_base(BASE_NAME, agreed)
    return ([] if refusal is None else [refusal]) + missed


class UndoRecord(TypedDict):
    kind: str
    target: str
    after: threeway.JSONObject
    before: bytes


def undo(path: Path) -> None:
    record = cast(
        "UndoRecord", plistlib.loads(path.read_bytes(), fmt=plistlib.FMT_BINARY)
    )
    config = codex_app_server.codex_home() / "config.toml"
    current = threeway.contents(config)
    if (
        record["kind"] != "codex"
        or str(config) != record["target"]
        or current is None
        or flattened(tomllib.loads(current.decode())) != record["after"]
    ):
        sys.exit("Codex config changed since the sync")
    threeway.replace_file(config, current, record.get("before"))
    if threeway.contents(config) != record.get("before"):
        sys.exit("Codex undo readback failed")


def main() -> None:
    match sys.argv[1:]:
        case ["--undo", record]:
            undo(Path(record))
            return
        case []:
            pass
        case _:
            sys.exit("Expected --undo RECORD or no arguments")
    if shutil.which("codex") is None:
        return
    not_landed = sync(codex_app_server.codex_home() / "config.toml")
    if len(not_landed) > 0:
        print(
            "These Codex settings did not land; the next run tries each again:",
            *not_landed,
            sep="\n  ",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
