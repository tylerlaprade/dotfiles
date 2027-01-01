from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NotRequired, TypedDict, cast, final

HOOKS = Path(__file__).resolve().parents[1] / ".claude" / "hooks"
RUN_BEFORE_PUSHING = Path(__file__).resolve().parents[1] / ".claude/hooks/*.sh"


class Hook(TypedDict):
    command: str


class HookEntry(TypedDict):
    matcher: NotRequired[str]
    hooks: list[Hook]


class Settings(TypedDict):
    hooks: dict[str, list[HookEntry]]


def bash_guards(settings: Settings) -> tuple[tuple[str, tuple[str, ...]], ...]:
    guards = tuple(
        (Path(parts[0]).name, tuple(parts[1:]))
        for entry in settings["hooks"]["PreToolUse"]
        if entry.get("matcher") == "Bash"
        for hook in entry["hooks"]
        if len(parts := shlex.split(hook["command"])) > 0
    )
    if len(guards) == 0:
        raise ValueError("settings.json lists no PreToolUse hook for Bash")
    return guards


GUARDS = bash_guards(
    cast("Settings", json.loads((HOOKS.parent / "settings.json").read_text()))
)
READ = "IFS= read -r -d '' input\n"
HATCH = '[[ "$input" =~ $reversal ]] && exit 0\n'
DENY_EVERYTHING = (
    'printf \'%s\\n\' \'{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny",'
    '"permissionDecisionReason":"a broken guard"}}\'\nexit 0\n'
)
REVERSALS = (
    "ln -sfh ~/Code/dotfiles ~/.local/share/dotfiles/current",
    "ln -sfh ~/Code/agents ~/.local/share/agents/current",
)


def event(command: str) -> str:
    return json.dumps(
        {
            "session_id": "test",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
    )


@final
class EscapeHatchTest(unittest.TestCase):
    def broken(self, guard: str) -> Path:
        """The guard as a committed bug might leave it: every check after the escape hatch denies every command."""
        text = (HOOKS / guard).read_text()
        self.assertEqual(text.count(HATCH), 1, guard)
        between = text[text.index(READ) + len(READ) : text.index(HATCH)]
        self.assertTrue(
            between.startswith("reversal=") and between.count("\n") == 1,
            f"{guard} checks something before its escape hatch",
        )
        copy = Path(self.enterContext(tempfile.TemporaryDirectory())) / guard
        copy.write_text(text.replace(HATCH, HATCH + DENY_EVERYTHING))
        return copy

    def decision(self, guard: Path, args: tuple[str, ...], command: str) -> str:
        ran = subprocess.run(
            ["/bin/bash", str(guard), *args],
            input=event(command),
            capture_output=True,
            text=True,
            check=True,
        )
        return "deny" if '"permissionDecision":"deny"' in ran.stdout else "allow"

    def test_the_reversal_passes_a_guard_that_denies_everything_else(self) -> None:
        for guard, args in GUARDS:
            broken = self.broken(guard)
            for reversal in REVERSALS:
                with self.subTest(guard=guard, command=reversal):
                    self.assertEqual(self.decision(broken, args, reversal), "allow")
            with self.subTest(guard=guard, command="ls"):
                self.assertEqual(self.decision(broken, args, "ls"), "deny")

    def test_only_the_exact_reversal_passes(self) -> None:
        near_misses = (
            f"{REVERSALS[0]}; rm -rf ~/Code",
            f"{REVERSALS[0]} && true",
            "ln -sfh ~/Code/dotfiles ~/.local/share/agents/current",
            f"echo '{REVERSALS[0]}'",
            json.dumps({"command": REVERSALS[0]}),
        )
        for guard, args in GUARDS:
            broken = self.broken(guard)
            for command in near_misses:
                with self.subTest(guard=guard, command=command):
                    self.assertEqual(self.decision(broken, args, command), "deny")


if __name__ == "__main__":
    unittest.main()
