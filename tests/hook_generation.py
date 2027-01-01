from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast, final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))

from global_hooks import (
    ANTIGRAVITY,
    GROK_FOLDER,
    OUTPUTS,
    ROOT,
    SOURCE,
    Record,
    changes,
    generate,
    grok_files,
)


@final
class GlobalHooksTest(unittest.TestCase):
    def test_generated_blocks_match_the_checkout(self) -> None:
        self.assertEqual(list(changes(ROOT)), [])

    def test_each_one_sided_hook_needs_a_reason(self) -> None:
        for harness in OUTPUTS:
            for reason in (None, "  ", True):
                with self.subTest(harness=harness, reason=reason):
                    rule: Record = {"event": "Stop", harness: {"command": "sample"}}
                    if reason is not None:
                        rule["reason"] = reason
                    with self.assertRaisesRegex(
                        ValueError, "sample: one-sided hook needs a reason"
                    ):
                        generate({"sample": rule}, harness)
                    rule["reason"] = "Only this harness supplies the event data."
                    self.assertIn("Stop", generate({"sample": rule}, harness))

    def test_drift_in_either_file_changes_only_its_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / SOURCE).parent.mkdir(parents=True)
            (root / SOURCE).write_text((ROOT / SOURCE).read_text())
            for relative in OUTPUTS.values():
                path = root / relative
                path.parent.mkdir(parents=True)
                path.write_text('{"other": [ 1, 2 ], "hooks": {}}')
            antigravity = root / ANTIGRAVITY[1]
            antigravity.parent.mkdir(parents=True)
            antigravity.write_text('{"other": [ 1, 2 ], "dotfiles": {}}')
            edits = changes(root)
            shared = {root / relative for relative in OUTPUTS.values()} | {antigravity}
            source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
            grok = {root / GROK_FOLDER / f"{name}.json" for name in grok_files(source)}
            self.assertEqual(set(edits), shared | grok)
            (root / GROK_FOLDER).mkdir(parents=True)
            for path, text in edits.items():
                if path in shared:
                    self.assertIn('"other": [ 1, 2 ]', text)
                path.write_text(text)
            self.assertEqual(changes(root), {})
            for path, text in edits.items():
                with self.subTest(path=path):
                    drift = text.replace('"command": "', '"command": "changed ')
                    self.assertNotEqual(drift, text)
                    path.write_text(drift)
                    self.assertEqual(changes(root), {path: text})
                    self.assertEqual(path.read_text(), drift)
                    path.write_text(text)

    def test_grok_gets_one_file_for_each_hook_and_refuses_an_unknown_one(self) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        files = grok_files(source)
        self.assertEqual(
            {path.stem for path in (ROOT / GROK_FOLDER).glob("*.json")}, set(files)
        )
        for name in (
            "git-signing-guard",
            "heavy-guard",
            "manifest-guard",
            "outward-acts",
            "failed-command-guard",
        ):
            with self.subTest(name=name):
                hooks = cast("Record", json.loads(files[name])["hooks"])
                self.assertEqual(set(hooks), {"PreToolUse"})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (SOURCE, *OUTPUTS.values(), ANTIGRAVITY[1]):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_text((ROOT / relative).read_text())
            stray = root / GROK_FOLDER / "stray.json"
            stray.parent.mkdir(parents=True)
            stray.write_text("{}")
            with self.assertRaisesRegex(ValueError, "stray"):
                changes(root)

    def test_every_guard_names_its_own_harness(self) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        for name, rule in source.items():
            for harness in rule.keys() - {"event", "reason"}:
                command = str(cast("Record", rule[harness])["command"])
                if any(
                    guard in command
                    for guard in ("heavy-guard", "manifest-guard", "failed-command-g")
                ):
                    with self.subTest(rule=name, harness=harness):
                        self.assertTrue(command.endswith(f" --harness {harness}"))

    def test_antigravity_offers_notes_before_invocation_without_continuing_a_stop(
        self,
    ) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        hooks = generate(source, ANTIGRAVITY[0])
        self.assertEqual(
            [row["command"] for row in hooks["PreInvocation"]],
            [
                'exec "$HOME/.local/share/agents/current/bossman/bin/pending-notes" antigravity'
            ],
        )
        self.assertNotIn("Stop", hooks)

    def test_antigravity_gets_every_guard_in_its_own_shape(
        self,
    ) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        hooks = generate(source, ANTIGRAVITY[0])
        by_matcher = {str(block["matcher"]): block for block in hooks["PreToolUse"]}
        outward = "call_mcp_tool|.*(chrome|browse|playwright|puppeteer|github).*"
        failed = "call_mcp_tool|.*([Dd]eploy|[Pp]ublish).*"
        self.assertEqual(
            set(by_matcher), {"run_command", "edit_file|write_file", outward, failed}
        )
        self.assertEqual(len(hooks["PreToolUse"]), len(by_matcher))
        commands = {
            matcher: str(cast("list[Record]", block["hooks"])[0]["command"])
            for matcher, block in by_matcher.items()
        }
        for command in commands.values():
            self.assertIn("antigravity-hook ", command)
        self.assertRegex(
            commands["run_command"],
            r"git-signing-guard\.sh -- \S+heavy-guard\.sh --harness antigravity$",
        )
        self.assertIn("manifest-guard.sh", commands["edit_file|write_file"])
        self.assertIn("outward_acts.py", commands[outward])
        self.assertIn("failed-command-guard.sh", commands[failed])
        saved = cast("Record", json.loads((ROOT / ANTIGRAVITY[1]).read_text()))
        self.assertEqual(saved[ANTIGRAVITY[2]], hooks)
        self.assertIn("session-guard", saved)

    def test_muse_runs_each_guard_on_its_own_tool_names(self) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        guards = {
            (str(block["matcher"]), str(hook["command"]).split("/")[-1])
            for block in generate(source, "muse")["PreToolUse"]
            for hook in cast("list[Record]", block["hooks"])
        }
        self.assertLessEqual(
            {
                ("bash|Bash", "heavy-guard.sh --harness muse"),
                ("edit_file|write_file", "manifest-guard.sh --harness muse"),
                (
                    "mcp__.*(chrome|browse|playwright|puppeteer|github).*",
                    'outward_acts.py"',
                ),
                (
                    "mcp__.*([Dd]eploy|[Pp]ublish).*",
                    "failed-command-guard.sh --harness muse",
                ),
            },
            guards,
        )
