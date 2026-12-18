from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))

from global_hooks import OUTPUTS, ROOT, SOURCE, Record, changes, generate

REPOSITORY = Path(__file__).resolve().parents[1]
HOOK_FILES = [
    REPOSITORY / ".agents/hooks/global.json",
    REPOSITORY / ".claude/settings.json",
    REPOSITORY / ".codex/hooks/global.json",
]


@final
class GlobalHooksTest(unittest.TestCase):
    def test_generated_blocks_match_the_checkout(self) -> None:
        self.assertEqual(list(changes(ROOT)), [])

    def test_every_hook_file_is_one_this_test_names(self) -> None:
        self.assertEqual([ROOT / SOURCE, *(ROOT / output for output in OUTPUTS.values())], HOOK_FILES)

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
            edits = changes(root)
            self.assertEqual(
                set(edits), {root / relative for relative in OUTPUTS.values()}
            )
            for path, text in edits.items():
                self.assertIn('"other": [ 1, 2 ]', text)
                path.write_text(text)
            self.assertEqual(changes(root), {})
            for path, text in edits.items():
                with self.subTest(path=path):
                    drift = text.replace("git-signing-guard", "changed")
                    path.write_text(drift)
                    self.assertEqual(changes(root), {path: text})
                    self.assertEqual(path.read_text(), drift)
                    path.write_text(text)
