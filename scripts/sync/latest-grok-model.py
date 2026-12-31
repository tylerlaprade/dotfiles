#!/opt/homebrew/bin/python3
from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import threeway
from settings_text import patch_toml

CONFIG = Path.home() / ".grok/config.toml"
FAST_MODEL = re.compile(r"grok-(\d+(?:\.\d+)*)-build-fast")


def version(model: str) -> tuple[int, ...] | None:
    matched = FAST_MODEL.fullmatch(model)
    return tuple(map(int, matched[1].split("."))) if matched is not None else None


def newer_model(current: str, listing: str) -> str | None:
    newest, newest_version = current, version(current)
    if newest_version is None:
        return None
    for model in cast("list[str]", re.findall(r"(?m)^\s*[-*]\s+(\S+)", listing)):
        listed = version(model)
        if listed is not None and listed > newest_version:
            newest, newest_version = model, listed
    return None if newest == current else newest


def available_models() -> str | None:
    listed = subprocess.run(
        ["grok", "models"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    output = listed.stdout + listed.stderr
    if "You are not authenticated." in output:
        print("Grok is signed out, so its default model was not checked.")
        return None
    if listed.returncode != 0:
        sys.exit(f"grok models exited {listed.returncode}:\n{output}")
    return listed.stdout


def main() -> None:
    before = threeway.contents(CONFIG)
    if before is None:
        return
    text = before.decode()
    models = cast("dict[str, object]", tomllib.loads(text).get("models", {}))
    current = models.get("default")
    if not isinstance(current, str) or version(current) is None:
        return
    listing = available_models()
    newest = None if listing is None else newer_model(current, listing)
    if newest is None:
        return
    after = patch_toml(text, {("models", "default"): newest})
    if after is None:
        sys.exit(f"Could not set {newest} in {CONFIG}")
    threeway.replace_file(CONFIG, before, after.encode())
    print(f"Grok's default model moved from {current} to {newest}.")


if __name__ == "__main__":
    main()
