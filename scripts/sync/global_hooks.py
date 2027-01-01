#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

from settings_text import patch_json

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ".agents/hooks/global.json"
OUTPUTS = {
    "claude": ".claude/settings.json",
    "codex": ".codex/hooks/global.json",
    "muse": ".config/muse/settings.json",
}
GROK = "grok"
GROK_FOLDER = ".grok/hooks"
ANTIGRAVITY = ("antigravity", ".gemini/config/hooks.json", "dotfiles")
HARNESSES = frozenset({*OUTPUTS, GROK, ANTIGRAVITY[0]})
FLAT_EVENTS = frozenset({"SessionStart", "PreInvocation", "PostInvocation", "Stop"})
type Record = dict[str, object]
type Hooks = dict[str, list[Record]]


def strings(value: object) -> list[str]:
    values = cast("list[object]", value) if isinstance(value, list) else [value]
    if len(values) == 0 or not all(
        isinstance(item, str) and item.strip() != "" for item in values
    ):
        raise ValueError(f"Expected nonempty strings, got {value!r}")
    return cast("list[str]", values)


def handlers(options: Record) -> list[Record]:
    command = options.get("command")
    if not isinstance(command, str) or command.strip() == "":
        raise ValueError("Missing hook command")
    entry = {"type": "command", **options}
    if "if" not in entry:
        return [entry]
    conditions = strings(entry.pop("if"))
    return [{"type": "command", "if": condition, **entry} for condition in conditions]


def antigravity_handlers(result: Hooks, rule: Record, harness: str) -> None:
    options = cast("Record", rule[harness]).copy()
    matcher = options.pop("matcher", None)
    for event in strings(options.pop("event", rule["event"])):
        handler = {"type": "command", **options}
        if event in FLAT_EVENTS:
            result.setdefault(event, []).append(handler)
        else:
            block: Record = {"matcher": matcher if matcher is not None else "*"}
            block["hooks"] = [handler]
            result.setdefault(event, []).append(block)


def generate(source: dict[str, Record], harness: str) -> Hooks:
    result: Hooks = {}
    groups: dict[tuple[str, object, object], list[Record]] = {}
    for name, rule in source.items():
        targets = rule.keys() & HARNESSES
        reason = rule.get("reason")
        if len(targets) == 0 or len(rule.keys() - HARNESSES - {"event", "reason"}) > 0:
            raise ValueError(f"{name}: invalid hook targets")
        if len(targets) == 1 and not (isinstance(reason, str) and reason.strip() != ""):
            raise ValueError(f"{name}: one-sided hook needs a reason")
        if harness not in targets:
            continue
        if harness == ANTIGRAVITY[0]:
            antigravity_handlers(result, rule, harness)
            continue
        options = cast("Record", rule[harness]).copy()
        matcher = options.pop("matcher", None)
        group = options.pop("group", name)
        for event in strings(options.pop("event", rule["event"])):
            key = event, matcher, group
            if key not in groups:
                groups[key] = []
                block: Record = {"matcher": matcher} if matcher is not None else {}
                block["hooks"] = groups[key]
                result.setdefault(event, []).append(block)
            groups[key].extend(handlers(options))
    return result


def grok_files(source: dict[str, Record]) -> dict[str, str]:
    files: dict[str, str] = {}
    for name, rule in source.items():
        if GROK not in rule:
            continue
        options = cast("Record", rule[GROK]).copy()
        [file] = strings(options.pop("file", None))
        if file in files:
            raise ValueError(f"{name}: {file} already holds another Grok hook")
        hooks = generate({name: {**rule, GROK: options}}, GROK)
        files[file] = json.dumps({"hooks": hooks}, indent=2) + "\n"
    return files


def grok_changes(root: Path, source: dict[str, Record]) -> dict[Path, str]:
    folder = root / GROK_FOLDER
    wanted = {
        folder / f"{name}.json": text for name, text in grok_files(source).items()
    }
    unknown = sorted(set(folder.glob("*.json")) - wanted.keys())
    if len(unknown) > 0:
        raise ValueError(f"{SOURCE} defines no Grok hook for {unknown}")
    return {
        path: text
        for path, text in wanted.items()
        if not path.exists() or path.read_text() != text
    }


def changes(root: Path) -> dict[Path, str]:
    source = cast("dict[str, Record]", json.loads((root / SOURCE).read_text()))
    edits = grok_changes(root, source)
    for harness, relative in OUTPUTS.items():
        path = root / relative
        text = path.read_text()
        settings = cast("Record", json.loads(text))
        hooks = generate(source, harness)
        if json.dumps(settings.get("hooks"), sort_keys=True) == json.dumps(
            hooks, sort_keys=True
        ):
            continue
        updated = patch_json(text, {("hooks",): hooks})
        if updated is None or json.loads(updated) != {**settings, "hooks": hooks}:
            raise ValueError(f"Cannot update hooks in {path}")
        edits[path] = updated
    antigravity_path = root / ANTIGRAVITY[1]
    text = antigravity_path.read_text()
    current = cast("Record", json.loads(text))
    hooks = generate(source, ANTIGRAVITY[0])
    if json.dumps(current.get(ANTIGRAVITY[2]), sort_keys=True) != json.dumps(
        hooks, sort_keys=True
    ):
        updated = patch_json(text, {(ANTIGRAVITY[2],): hooks})
        if updated is None or json.loads(updated) != {**current, ANTIGRAVITY[2]: hooks}:
            raise ValueError(f"Cannot update hooks in {antigravity_path}")
        edits[antigravity_path] = updated
    return edits


class Options(argparse.Namespace):
    write: bool


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Check global hooks against {SOURCE}")
    parser.add_argument(
        "--write", action="store_true", help="Regenerate every harness's hooks"
    )
    args = parser.parse_args(namespace=Options())
    edits = changes(ROOT)
    if len(edits) > 0 and not args.write:
        for path in edits:
            print(
                f"{path} differs from {SOURCE}. Reconcile edits before running scripts/sync/global_hooks.py --write",
                file=sys.stderr,
            )
        return 1
    for path, text in edits.items():
        path.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
