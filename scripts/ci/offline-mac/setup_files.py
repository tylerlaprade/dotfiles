#!/usr/bin/python3
"""Usage: setup_files.py REPO

Names the files the offline Mac check's setup never runs, so that a push of only those needs no such check, and proves
it: with REPO, check.sh's copy of the repository, it replaces each of them with one that reports to the stand-ins when it
runs. A file that setup starts running then fails the check until it leaves UNUSED. The setup of a real Mac also runs
resume_schedule.py, once the Mac has the signing identity, and commit-own, for changes in dotfiles-private. The check has
neither, so running it could say nothing about those two. The settings data the syncs carry between
the Macs is used by the setup, but a push of it waits for the daily run.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

REPORTER = "not-part-of-the-setup"
UNUSED = re.compile(
    r"""
    (?: tests | docs | \.github | \.agents/skills | \.claude/hooks | \.claude/rules ) / .*
    | scripts/ci/ (?! offline-mac/ ) .*
    | (?: .*/ )? [^/]+ \.md
    | \.claude/statusline\.sh
    | scripts/ (?:
        agent-sweep | agent-trailers | approve-code | ci-wait | claude-offers-seen | comment_check
        | keychain-unlocked | latest_failed_command | listening-allowance | mac_in_use | machine-facts | markdown-links
        | private_strings_check | probe-purge
        | push-tests | resume_schedule | rex-screenshot | share-file | skill-audit | tell-tyler
      ) \.py
    | scripts/ (?:
        agent-trailers | antigravity-hook | approve-install | comment-check | commit-own | commit-turn
        | private-strings-check
      ) \.sh
    | scripts/ (?: rex-mute-workers\.lua | spawned-tab\.zsh )
    | scripts/bin/ (?:
        claude-memlab | claude-prompt-broker | claude-usage | claudex | claudex-env | gh-background | gh-pr-lookup
        | gh-pr-status | ghostty-tab | git-co | git-get | git-meta | git-pr | git-status-line | git-sync | gt-status
        | lock-screen | netcup | resume | review-tab | rex-tab | run-on-host | spawn-session | terminal-tab
      ) \.sh
    | scripts/bin/claudex-routes\.json
    | scripts/bin/ (?:
        agent-send | agent-sweep | antigravity-hook | approve-code | approve-install | ci-wait | claude-offers-seen
        | commit-own | failed-command-guard | ios-install | listening-allowance | machine-facts | probe-purge
        | rex-screenshot | share-file
        | skill-audit | tell-tyler
      )
    | scripts/setup/audit-before-wipe\.sh
    | scripts/sync/ (?: back-up-agent-history | cargo-sweep | prune-caches | prune-messages-attachments ) \.sh
    | scripts/sync/sweep_incremental \.py
    """,
    re.VERBOSE,
)
LEFT_TO_THE_DAILY_RUN = (
    ".agents/hooks/global.json",
    ".claude/settings.json",
    ".codex/hooks/global.json",
    ".config/graphite/preferences.json",
    ".config/helix/languages.toml",
    ".config/muse/settings.json",
    ".config/zed/settings.json",
    ".gemini/antigravity-cli/settings.json",
    ".gemini/config/hooks.json",
    ".grok/config.toml",
    "scripts/setup/browser-local-state/*.json",
    "scripts/setup/codex-settings.json",
    "scripts/setup/default-apps.json",
    "scripts/setup/dock.json",
    "scripts/setup/hex-settings.json",
    "scripts/setup/login-items.json",
    "scripts/setup/macos-defaults/*.json",
    "scripts/setup/macos-plists/*.plist",
    "scripts/setup/night-shift.json",
)


def needs_the_check(path: str) -> bool:
    return UNUSED.fullmatch(path) is None and not any(
        fnmatch.fnmatchcase(path, pattern) for pattern in LEFT_TO_THE_DAILY_RUN
    )


def broken(path: Path) -> str:
    first = path.read_text(errors="replace").partition("\n")[0]
    shebang = f"{first}\n" if first.startswith("#!") else ""
    if path.suffix == ".py" or "python" in shebang:
        return f'{shebang}import subprocess\n\nsubprocess.run(["{REPORTER}", __file__], check=True)\n'
    return f'{shebang}{REPORTER} "$0"\nexit 1\n'


def main() -> None:
    repo = Path(sys.argv[1])
    tracked = subprocess.run(
        ["git", "-C", str(repo), "ls-files"], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    for name in tracked:
        path = repo / name
        if UNUSED.fullmatch(name) is not None and not path.is_symlink():
            _ = path.write_text(broken(path))


if __name__ == "__main__":
    main()
