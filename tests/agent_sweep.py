from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/agent-sweep.py"


class Sweep(Protocol):
    HOME: Path
    LEADS: Path
    runtime_records: Callable[[], list[dict[str, object]]]

    def sweep(self) -> list[dict[str, object]]: ...


def loaded() -> Sweep:
    spec = spec_from_file_location("agent_sweep", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Sweep", module)


class NativeSweepTest(unittest.TestCase):
    def test_distinct_native_threads_share_a_server_without_collapsing(self) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.HOME = Path(folder)
            module.LEADS = Path(folder) / "leads"
            module.LEADS.touch()
            records = {
                "01a25b82-first": {
                    "sessionId": "01a25b82-first",
                    "name": "First",
                    "harness": "codex",
                    "status": "busy",
                    "statusUpdatedAt": 1000,
                    "serverPid": 123,
                },
                "01a25b82-second": {
                    "sessionId": "01a25b82-second",
                    "name": "Second",
                    "harness": "codex",
                    "status": "idle",
                    "statusUpdatedAt": 1000,
                    "serverPid": 123,
                    "turn": {
                        "id": "failed-turn",
                        "status": "failed",
                        "error": {"message": "Quota"},
                    },
                },
            }
            result = subprocess.CompletedProcess(
                [str(module.LEADS), "sessions"], 0, json.dumps(records), ""
            )
            with mock.patch("subprocess.run", return_value=result) as requested:
                found = module.sweep()
            requested.assert_called_once()
            self.assertEqual([row["session"] for row in found], list(records))
            self.assertEqual(found[0]["status"], "busy")
            self.assertEqual(found[1]["problems"], ["api error"])

    def test_missing_required_native_discovery_is_not_an_empty_session_list(
        self,
    ) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.LEADS = Path(folder) / "absent-leads"
            with self.assertRaisesRegex(RuntimeError, "required native"):
                module.runtime_records()

    def test_a_broken_native_discovery_reports_failure_instead_of_hiding_threads(
        self,
    ) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.LEADS = Path(folder) / "leads"
            module.LEADS.touch()
            result = subprocess.CompletedProcess(
                [str(module.LEADS), "sessions"], 2, "", "native failure"
            )
            with (
                mock.patch("subprocess.run", return_value=result),
                self.assertRaisesRegex(RuntimeError, "native failure"),
            ):
                module.runtime_records()


if __name__ == "__main__":
    unittest.main()
