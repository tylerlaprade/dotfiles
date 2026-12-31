from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast, final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))

from global_hooks import ANTIGRAVITY, OUTPUTS, ROOT, SOURCE, Record, changes, generate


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
            self.assertEqual(
                set(edits),
                {root / relative for relative in OUTPUTS.values()} | {antigravity},
            )
            for path, text in edits.items():
                self.assertIn('"other": [ 1, 2 ]', text)
                path.write_text(text)
            self.assertEqual(changes(root), {})
            for path, text in edits.items():
                with self.subTest(path=path):
                    drift = text.replace(
                        "git-signing-guard"
                        if "git-signing-guard" in text
                        else "heavy-guard.sh",
                        "changed",
                    )
                    path.write_text(drift)
                    self.assertEqual(changes(root), {path: text})
                    self.assertEqual(path.read_text(), drift)
                    path.write_text(text)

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

    def test_antigravity_gets_the_shell_and_browser_checks_in_its_own_shape(
        self,
    ) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        hooks = generate(source, ANTIGRAVITY[0])
        by_matcher = {str(block["matcher"]): block for block in hooks["PreToolUse"]}
        self.assertEqual(set(by_matcher), {"run_command", ".*browse.*"})
        commands = {
            matcher: str(cast("list[Record]", block["hooks"])[0]["command"])
            for matcher, block in by_matcher.items()
        }
        self.assertIn("antigravity-hook", commands["run_command"])
        self.assertIn("heavy-guard.sh --harness antigravity", commands["run_command"])
        self.assertIn("outward_acts.py", commands[".*browse.*"])
        saved = cast("Record", json.loads((ROOT / ANTIGRAVITY[1]).read_text()))
        self.assertEqual(saved[ANTIGRAVITY[2]], hooks)
        self.assertIn("session-guard", saved)

    def test_muse_runs_the_shell_guard(self) -> None:
        source = cast("dict[str, Record]", json.loads((ROOT / SOURCE).read_text()))
        commands = [
            str(hook["command"])
            for block in generate(source, "muse")["PreToolUse"]
            for hook in cast("list[Record]", block["hooks"])
        ]
        self.assertIn("$HOME/.claude/hooks/heavy-guard.sh --harness muse", commands)
