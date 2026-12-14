"""Runs scripts/ci/upstream-report.py on folders shaped like what upstream-mac.sh finds, against a stand-in gh that
answers with the last Upstream run's report and Checks' result, and reads the annotations and report it writes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "upstream-report.py"
REPOSITORY = "tylerlaprade/dotfiles"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
AVEC_ERROR = "Error: avec: It seems the App source '/opt/homebrew/Caskroom/avec/1.0.1/Avec.app' is not there."
GH = """
import json, shutil, sys
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
answers = json.loads((state / "answers.json").read_text())
if arguments[:2] == ["run", "download"]:
    folder = Path(arguments[arguments.index("--dir") + 1])
    (folder / "report.json").write_text(json.dumps(answers["download " + arguments[2]]))
    sys.exit(0)
path = arguments[1]
if path not in answers:
    sys.exit(f"unexpected gh {arguments}")
print(json.dumps(answers[path]))
"""


class UpstreamReportTest(unittest.TestCase):
    state: Path
    found: Path
    environment: dict[str, str]

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        self.found = self.state / "found"
        bin_folder = self.state / "bin"
        bin_folder.mkdir()
        gh = bin_folder / "gh"
        _ = gh.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -I -c \'{GH}\' "{self.state}" "$@"\n'
        )
        gh.chmod(0o755)
        self.environment = os.environ | {
            "PATH": f"{bin_folder}:{os.environ['PATH']}",
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_RUN_ID": "300",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF_NAME": "master",
            "GITHUB_STEP_SUMMARY": str(self.state / "summary.md"),
        }
        self.answer(last_report={}, checks="success")

    def answer(self, last_report: dict[str, str], checks: str) -> None:
        runs = f"repos/{REPOSITORY}/actions/workflows/upstream.yml/runs?event=schedule&branch=master&status=completed&per_page=10"
        answers = {
            runs: {"workflow_runs": [{"id": 300}, {"id": 200}]},
            f"repos/{REPOSITORY}/actions/runs/200/artifacts": {
                "artifacts": [{"name": "upstream-report"}]
            },
            "download 200": {"breakages": last_report},
            f"repos/{REPOSITORY}/actions/workflows/checks.yml/runs?head_sha={COMMIT}&per_page=1": {
                "workflow_runs": [{"conclusion": checks}]
            },
        }
        _ = (self.state / "answers.json").write_text(json.dumps(answers))

    def role(self, role: str, files: dict[str, str]) -> None:
        folder = self.found / role
        folder.mkdir(parents=True)
        for name, text in files.items():
            _ = (folder / name).write_text(text)

    def report(self) -> tuple[int, list[str], dict[str, str]]:
        result = subprocess.run(
            [sys.executable, SCRIPT, self.found, self.state / "report"],
            capture_output=True,
            text=True,
            env=self.environment,
            check=False,
        )
        self.assertEqual(result.stderr, "")
        report = cast(
            "dict[str, dict[str, str]]",
            json.loads((self.state / "report" / "report.json").read_text()),
        )
        return result.returncode, result.stdout.splitlines(), report["breakages"]

    def test_a_new_cask_breakage_fails_the_run_and_says_what_changed_and_that_checks_passed(
        self,
    ) -> None:
        avec = f"cask\tavec\t{AVEC_ERROR}\n"
        failed = "These steps failed. Their output is above; fix the cause, then run install.sh again:\n  - Homebrew packages\n"
        self.role("agent", {"first-run.status": "0\n", "second-run.status": "0\n"})
        self.role(
            "personal",
            {
                "missing.tsv": avec,
                "first-run.log": failed,
                "first-run.status": "1\n",
                "second-run.status": "1\n",
            },
        )
        code, annotations, breakages = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(list(breakages), ["cask avec"])
        self.assertEqual(len(annotations), 1)
        self.assertTrue(
            annotations[0].startswith(
                "::error title=Upstream%3A cask avec::Homebrew's cask avec no longer installs."
            )
        )
        self.assertIn(AVEC_ERROR, annotations[0])
        self.assertIn(
            "https://github.com/Homebrew/homebrew-cask/commits/main/Casks/a/avec.rb",
            annotations[0],
        )
        self.assertIn("(on a fresh personal Mac)", annotations[0])
        self.assertTrue(
            annotations[0].endswith(
                "Checks passed on 0123456, so dotfiles' own code is fine and this changed upstream."
            )
        )

    def test_a_breakage_the_last_report_had_is_a_warning_and_the_run_passes(
        self,
    ) -> None:
        self.role(
            "personal",
            {"missing.tsv": f"cask\tavec\t{AVEC_ERROR}\n", "first-run.status": "1\n"},
        )
        self.answer(last_report={"cask avec": "reported before"}, checks="success")
        code, annotations, _ = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(len(annotations), 1)
        self.assertTrue(
            annotations[0].startswith(
                "::warning title=Still broken upstream%3A cask avec::"
            )
        )

    def test_a_cleared_breakage_is_a_notice_and_leaves_the_report(self) -> None:
        self.role("agent", {"first-run.status": "0\n", "second-run.status": "0\n"})
        self.answer(
            last_report={"cask avec": "Homebrew's cask avec no longer installs."},
            checks="success",
        )
        code, annotations, breakages = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(breakages, {})
        self.assertEqual(
            annotations,
            [
                "::notice title=Sets up again%3A cask avec::No longer broken: Homebrew's cask avec no longer installs."
            ],
        )

    def test_an_installer_step_and_a_second_run_change_are_each_reported_once_across_roles(
        self,
    ) -> None:
        failed = "These steps failed. Their output is above; fix the cause, then run install.sh again:\n  - Grok: curl -fsSL https://x.ai/cli/install.sh\n"
        drift = "--- before.txt\n+++ after.txt\n@@ -1 +1 @@\n-modified: .claude/settings.json\n+ M .claude/settings.json\n"
        for role in ("agent", "personal"):
            self.role(
                role,
                {
                    "first-run.log": failed,
                    "first-run.status": "1\n",
                    "second-run.diff": drift,
                },
            )
        code, annotations, breakages = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(
            sorted(breakages),
            ["install.sh step Grok", "second run of install.sh changed the setup"],
        )
        self.assertIn(
            "install.sh's step Grok: curl -fsSL https://x.ai/cli/install.sh failed. (on a fresh agent and personal Mac)",
            breakages["install.sh step Grok"],
        )
        self.assertIn(
            "-modified: .claude/settings.json; + M .claude/settings.json",
            breakages["second run of install.sh changed the setup"],
        )
        self.assertEqual(len(annotations), 2)

    def test_a_breakage_on_a_commit_whose_checks_failed_may_be_our_code(self) -> None:
        self.role(
            "agent",
            {
                "first-run.log": "Installing\nTraceback\nKeyError: 'x'\n",
                "first-run.status": "1\n",
            },
        )
        self.answer(last_report={}, checks="failure")
        code, annotations, _ = self.report()
        self.assertEqual(code, 1)
        self.assertIn(
            "The first-run of install.sh failed. It ended: Installing / Traceback / KeyError: 'x'",
            annotations[0],
        )
        self.assertTrue(
            annotations[0].endswith(
                "Checks ended failure on 0123456 too, so this may be dotfiles' own code."
            )
        )


if __name__ == "__main__":
    _ = unittest.main()
