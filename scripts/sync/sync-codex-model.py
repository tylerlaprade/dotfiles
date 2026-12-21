#!/opt/homebrew/bin/python3
"""Points Codex's configured model at the newest one Codex offers, so a new model reaches every session without an edit.

Codex ranks its models in ~/.codex/models_cache.json, priority 1 first, and marks the ones it keeps out of its picker
"hide". The first entry whose visibility is "list" is the newest. When ~/.codex/config.toml's top-level `model` names
another, this rewrites that one line and removes the top-level `model_reasoning_effort`, because an effort chosen for
the old model means something else on a new one; every other byte of the file stays. A change is printed on stdout as
one line naming the old model, the new model and the effort removed, which the daily sync files on the agent ledger so a
lead can choose an effort for the new model. A missing cache, a cache with no listed model, or a config with no
top-level `model` changes nothing and says so on stderr.

  sync-codex-model.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import cast

MODEL_LINE = re.compile(r'^model = "([^"\n]*)"[ \t]*$', re.MULTILINE)
EFFORT_LINE = re.compile(r'^model_reasoning_effort = ("[^"\n]*")[ \t]*\n', re.MULTILINE)
TABLE_HEADER = re.compile(r"^\[", re.MULTILINE)


def newest_listed_model(cache: Path) -> str | None:
    if not cache.is_file():
        return None
    models = cast("list[dict[str, str | int]]", json.loads(cache.read_text())["models"])
    listed = [model for model in models if model["visibility"] == "list"]
    if len(listed) == 0:
        return None
    return str(min(listed, key=lambda model: int(model["priority"]))["slug"])


def switch_model(text: str, model: str) -> tuple[str, str, str] | None:
    header = TABLE_HEADER.search(text)
    split = len(text) if header is None else header.start()
    top, tables = text[:split], text[split:]
    current = MODEL_LINE.search(top)
    if current is None or current.group(1) == model:
        return None
    top = top[: current.start()] + f'model = "{model}"' + top[current.end() :]
    effort = EFFORT_LINE.search(top)
    removed = "none"
    if effort is not None:
        removed = effort.group(1)
        top = top[: effort.start()] + top[effort.end() :]
    return top + tables, current.group(1), removed


def main() -> int:
    codex = Path.home() / ".codex"
    model = newest_listed_model(codex / "models_cache.json")
    if model is None:
        print(
            "Codex model unchanged: no listed model in models_cache.json",
            file=sys.stderr,
        )
        return 0
    config = codex / "config.toml"
    if not config.is_file():
        print("Codex model unchanged: no config.toml", file=sys.stderr)
        return 0
    switched = switch_model(config.read_text(), model)
    if switched is None:
        return 0
    text, old, removed = switched
    config.write_text(text)
    print(
        f"Codex model changed from {old} to {model}; removed model_reasoning_effort {removed}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
