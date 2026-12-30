#!/opt/homebrew/bin/python3
"""Bidirectional sync of Helix languages.toml with local-only secrets.

The repo copy contains a SOURCERY_TOKEN placeholder. The live copy has the real
token injected from ~/.config/sourcery/auth.yaml. On sync, non-secret edits
flow both ways by a three-way comparison against the last synced text (see
threeway.py), while the token never touches the repo.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import cast

import threeway

repo_path, local_path = Path(sys.argv[1]), Path(sys.argv[2])

PLACEHOLDER = "SOURCERY_TOKEN"
AUTH_YAML = Path("~/.config/sourcery/auth.yaml").expanduser()


def read(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text()


def write(path: Path, before: str, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = cast("threeway.JSONObject", tomllib.loads(before))
    candidate = cast("threeway.JSONObject", tomllib.loads(content))
    if (previous.keys() - candidate.keys()) != threeway.removals(
        previous, candidate, previous
    ):
        sys.exit(f"Helix merge would lose settings in {path}")
    threeway.replace_file(
        path, before.encode() if path.exists() else None, content.encode()
    )
    threeway.record_written(path)


def get_token() -> str:
    """Read the Sourcery token from auth.yaml."""
    text = read(AUTH_YAML)
    for line in text.splitlines():
        if line.startswith("sourcery_token:"):
            return line.split(":", 1)[1].strip()
    return ""


def redact(content: str, token: str) -> str:
    """Replace real token with placeholder."""
    if token != "":
        return content.replace(token, PLACEHOLDER)
    return content


def inject(content: str, token: str) -> str:
    """Replace placeholder with real token."""
    if token != "":
        return content.replace(PLACEHOLDER, token)
    return content


token = get_token()
repo_content = read(repo_path)
local_content = read(local_path)

local_redacted = redact(local_content, token) if local_content != "" else ""
for text in (repo_content, local_redacted):
    servers = cast("threeway.JSONObject", tomllib.loads(text)).get("language-server")
    if (
        isinstance(servers, dict)
        and isinstance(server := servers.get("sourcery"), dict)
        and isinstance(config := server.get("config"), dict)
        and config.get("token", PLACEHOLDER) != PLACEHOLDER
    ):
        sys.exit("Helix: local credential cannot be separated from settings")
recorded = threeway.load_base("helix-languages")
# The text is wrapped in a dict, and a dict holding "" is still truthy, so a
# merge with no base would adopt an empty repo file and wipe the live one.
if recorded is None:
    merged = repo_content if repo_content != "" else local_redacted
    targets = threeway.Sides({"text": merged}, {"text": merged})
else:
    base = threeway.Sides(
        threeway.strings(recorded.live), threeway.strings(recorded.repo)
    )
    targets = threeway.merge(
        base,
        {"text": local_redacted} if local_redacted.strip() != "" else {},
        {"text": repo_content} if repo_content.strip() != "" else {},
    )

shared = targets.repo.get("text", "")
if shared not in {"", repo_content}:
    write(repo_path, repo_content, shared)

# Always write live file with real token
live_content = inject(targets.live.get("text", local_redacted), token)
if live_content != local_content:
    threeway.log_applied(
        "helix-languages", str(local_path), {"text": "updated from repo"}
    )
    write(local_path, local_content, live_content)

threeway.save_base("helix-languages", targets)
