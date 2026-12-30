from __future__ import annotations

import re
import tempfile
from pathlib import Path

import threeway

LIMIT = 24_000
SHARED = Path(".agents/AGENTS.md")
PRESENTATION = Path(".gemini/antigravity-cli/presentation.md")
FIRST = Path(".gemini/GEMINI.md")
SECOND = Path(".gemini/config/AGENTS.md")


def rendered(repo: Path) -> dict[Path, bytes]:
    shared = (repo / SHARED).read_bytes()
    text = shared + b"\n" + (repo / PRESENTATION).read_bytes()
    if b"@[" in text:
        raise ValueError("Antigravity expands rule includes before counting bytes")
    cuts = [
        match.start()
        for match in re.finditer(rb"(?m)^- ", shared)
        if 0 < match.start() <= LIMIT and len(text) - match.start() <= LIMIT
    ]
    if len(cuts) == 0:
        raise ValueError(
            "Cannot fit intact shared instructions in two Antigravity rule files"
        )
    cut = min(cuts, key=lambda index: abs(len(text) - 2 * index))
    return {FIRST: text[:cut], SECOND: text[cut:]}


def sync(repo: Path, home: Path) -> None:
    parts = rendered(repo)
    state = threeway.BASE_DIR / "antigravity-rules"
    state.mkdir(parents=True, exist_ok=True)
    for relative in parts:
        target = home / relative
        allowed = {state / relative.name}
        if relative == FIRST:
            allowed.add(repo / SHARED)
        if target.is_symlink():
            if target.readlink() not in allowed:
                raise ValueError(f"Unmanaged rule link at {target}")
        elif target.exists():
            raise ValueError(f"Unmanaged rule file at {target}")
    for relative, data in parts.items():
        path = state / relative.name
        threeway.replace_file(path, threeway.contents(path), data)
    for relative in parts:
        target = home / relative
        path = state / relative.name
        if target.is_symlink() and target.readlink() == path:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            link = Path(folder) / target.name
            link.symlink_to(path)
            _ = link.replace(target)
