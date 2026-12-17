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
FAILED_HEADER = "These steps failed. Their output is above; fix the cause, then run install.sh again:\n"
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

    def answer(
        self, last_report: dict[str, str], checks: str, macs: str = "success"
    ) -> None:
        runs = f"repos/{REPOSITORY}/actions/workflows/upstream.yml/runs?event=workflow_dispatch&branch=master&status=completed&per_page=10"
        answers = {
            runs: {"workflow_runs": [{"id": 300}, {"id": 200}]},
            f"repos/{REPOSITORY}/actions/runs/200/artifacts": {
                "artifacts": [{"name": "upstream-report"}]
            },
            "download 200": {"breakages": last_report},
            f"repos/{REPOSITORY}/actions/workflows/checks.yml/runs?head_sha={COMMIT}&per_page=1": {
                "workflow_runs": [{"conclusion": checks}]
            },
            f"repos/{REPOSITORY}/actions/workflows/checks-macs.yml/runs?per_page=10": {
                "workflow_runs": [
                    {
                        "display_title": "Checks on Macs for 9999999",
                        "conclusion": "failure",
                    },
                    {
                        "display_title": f"Checks on Macs for {COMMIT}",
                        "conclusion": macs,
                    },
                ]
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

    def failed_steps(self, *steps: str) -> str:
        return FAILED_HEADER + "".join(f"  - {step}\n" for step in steps)

    def test_a_cask_whose_download_lacks_its_app_is_upstream_and_names_the_cask(
        self,
    ) -> None:
        self.role("agent", {"first-run.status": "0\n", "second-run.status": "0\n"})
        self.role(
            "personal",
            {
                "missing.tsv": f"cask\tavec\t{AVEC_ERROR}\n",
                "first-run.log": self.failed_steps(
                    "Homebrew packages: apply-brewfile.sh"
                ),
                "first-run.status": "1\n",
            },
        )
        code, annotations, breakages = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(list(breakages), ["cask avec"])
        self.assertEqual(
            annotations,
            [
                (
                    "::error title=Upstream%3A cask avec::Upstream: Homebrew's cask avec no longer installs: its download no "
                    f"longer holds the app the cask names. brew says: {AVEC_ERROR} Its history: "
                    "https://github.com/Homebrew/homebrew-cask/commits/main/Casks/a/avec.rb (on a fresh personal Mac) "
                    "Checks passed on 0123456."
                )
            ],
        )

    def test_a_formula_whose_checksum_changed_is_upstream(self) -> None:
        mismatch = "Error: SHA256 mismatch Expected: 1f2e Actual: 9a8b File: ripgrep--15.1.0.tar.gz"
        self.role(
            "agent",
            {"missing.tsv": f"brew\tripgrep\t{mismatch}\n", "first-run.status": "1\n"},
        )
        _, _, breakages = self.report()
        self.assertTrue(
            breakages["formula ripgrep"].startswith(
                "Upstream: Homebrew's formula ripgrep no longer installs: its download no longer matches its checksum."
            )
        )

    def test_recovered_download_keeps_the_error_and_only_unrelated_drift(self) -> None:
        error = "::error::Download failed on Cask 'chatgpt' with message: Download failed: https://example.com/app.zip"
        log = (
            f"Applying Brewfile...\n{error}\n"
            "Installing another app means you agree\nlicense\nterms\nInstalling chatgpt has failed!\nbrew bundle failed!\n"
            "Homebrew packages failed with exit status 1.\n"
        ) + self.failed_steps("Homebrew packages: apply-brewfile.sh")
        self.role(
            "agent",
            {
                "first-run.log": log,
                "first-run.status": "1",
                "second-run.status": "0",
                "second-run.diff": "+chatgpt\n+ChatGPT.app\n+Other.app\n-old\n",
            },
        )
        code, _, breakages = self.report()
        self.assertEqual(code, 1)
        message = breakages["install.sh step Homebrew packages"]
        self.assertTrue(message.startswith("Upstream:"))
        self.assertIn(error, message)
        drift = breakages["second run of install.sh changed the setup"]
        self.assertIn("+Other.app; -old", drift)
        self.assertNotIn("chatgpt", drift.casefold())

    def test_an_installer_that_did_not_download_is_upstream_with_curls_words(
        self,
    ) -> None:
        url = "https://x.ai/cli/install.sh"
        log = (
            "Installing Grok...\ncurl: (22) The requested URL returned error: 404\n"
            f"Grok failed: its installer did not download from {url}.\n"
        ) + self.failed_steps(f"Grok: curl -fsSL {url}")
        self.role("agent", {"first-run.log": log, "first-run.status": "1\n"})
        _, annotations, breakages = self.report()
        self.assertEqual(
            breakages["install.sh step Grok"],
            f"Upstream: install.sh's step Grok: curl -fsSL {url} failed: its download failed. Its output ended: curl: (22) "
            f"The requested URL returned error: 404 / Grok failed: its installer did not download from {url}. (on a fresh "
            "agent Mac)",
        )
        self.assertTrue(
            annotations[0].startswith(
                "::error title=Upstream%3A install.sh step Grok::"
            )
        )

    def test_a_step_whose_host_could_not_be_reached_is_upstream(self) -> None:
        log = (
            "Installing Hex...\ncurl: (6) Could not resolve host: anoma.ly\nHex failed with exit status 6.\n"
        ) + self.failed_steps(
            "Hex: /Users/runner/Code/dotfiles/scripts/setup/install-hex.sh"
        )
        self.role("agent", {"first-run.log": log, "first-run.status": "1\n"})
        _, _, breakages = self.report()
        self.assertIn(
            "install-hex.sh failed: the network or the download's host failed.",
            breakages["install.sh step Hex"],
        )

    def test_a_run_the_runner_cut_short_is_upstream(self) -> None:
        log = "Installing cw...\nerror: failed to write target/release/cw\nNo space left on device (os error 28)\n"
        self.role("agent", {"first-run.log": log, "first-run.status": "1\n"})
        self.answer(last_report={}, checks="failure")
        _, annotations, breakages = self.report()
        self.assertTrue(
            breakages["first-run of install.sh"].startswith(
                "Upstream: the first-run of install.sh failed: the runner failed."
            )
        )
        self.assertTrue(annotations[0].endswith("Checks ended failure on 0123456."))

    def test_checks_on_macs_failing_on_the_commit_shows_in_the_result(self) -> None:
        self.role("agent", {"first-run.log": "x\n", "first-run.status": "1\n"})
        self.answer(last_report={}, checks="success", macs="failure")
        _, annotations, _ = self.report()
        self.assertTrue(annotations[0].endswith("Checks ended failure on 0123456."))

    def test_a_step_of_ours_failing_is_possibly_our_code_even_when_checks_passed(
        self,
    ) -> None:
        log = (
            "curl: (6) Could not resolve host: example.com\n--- Codex: codex update\n"
            "Traceback (most recent call last):\nKeyError: 'hooks'\nCodex hook trust failed with exit status 1.\n"
        ) + self.failed_steps(
            "Codex hook trust: /Users/runner/Code/dotfiles/scripts/sync/trust-codex-hooks.py"
        )
        self.role("agent", {"first-run.log": log, "first-run.status": "1\n"})
        code, annotations, _ = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(
            annotations,
            [
                (
                    "::error title=Maybe dotfiles' code%3A install.sh step Codex hook trust::Possibly dotfiles' own code: "
                    "install.sh's step Codex hook trust: /Users/runner/Code/dotfiles/scripts/sync/trust-codex-hooks.py "
                    "failed, with no failed download, network or runner in its output. Its output ended: Traceback (most "
                    "recent call last): / KeyError: 'hooks' / Codex hook trust failed with exit status 1. (on a fresh agent "
                    "Mac) Checks passed on 0123456."
                )
            ],
        )

    def test_a_brew_error_that_names_no_download_is_possibly_our_code(self) -> None:
        missing = 'brew\tfdd\tError: No available formula with the name "fdd".\n'
        self.role("agent", {"missing.tsv": missing, "first-run.status": "1\n"})
        _, annotations, breakages = self.report()
        self.assertEqual(
            breakages["formula fdd"],
            "Possibly dotfiles' own code: Homebrew's formula fdd did not install, and brew names no failed download, "
            'network or runner. brew says: Error: No available formula with the name "fdd". (on a fresh agent Mac)',
        )
        self.assertTrue(
            annotations[0].startswith(
                "::error title=Maybe dotfiles' code%3A formula fdd::"
            )
        )

    def test_a_second_run_that_changes_the_setup_is_possibly_our_code_reported_once_for_both_roles(
        self,
    ) -> None:
        drift = "--- before.txt\n+++ after.txt\n@@ -1 +1 @@\n-ReduceMotionEnabled 0\n+ReduceMotionEnabled 1\n"
        for role in ("agent", "personal"):
            self.role(role, {"second-run.diff": drift})
        code, annotations, breakages = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(
            breakages,
            {
                "second run of install.sh changed the setup": "Possibly dotfiles' own code: a second install.sh run "
                "changed what the first set up: -ReduceMotionEnabled 0; +ReduceMotionEnabled 1 (on a fresh agent and "
                "personal Mac)"
            },
        )
        self.assertEqual(len(annotations), 1)

    def test_third_party_tests_failing_without_a_network_error_are_possibly_our_code(
        self,
    ) -> None:
        log = (
            "FAIL: test_purge_removes_the_probe\nAssertionError: 'gone' != 'kept'\nFAILED (failures=1)\n"
            "::error::Failed: tests/probe_purge.py\n"
        )
        self.role("agent", {"third-party.log": log, "third-party.status": "1\n"})
        _, _, breakages = self.report()
        self.assertTrue(
            breakages["tests that drive third-party programs"].startswith(
                "Possibly dotfiles' own code: the tests that drive the real third-party programs failed: "
                "tests/probe_purge.py, with no failed download"
            )
        )

    def test_a_breakage_the_last_report_had_is_a_warning_and_the_run_passes(
        self,
    ) -> None:
        self.role(
            "personal",
            {
                "missing.tsv": f"cask\tavec\t{AVEC_ERROR}\n",
                "first-run.log": self.failed_steps(
                    "Homebrew packages: apply-brewfile.sh"
                ),
                "first-run.status": "1\n",
            },
        )
        self.answer(last_report={"cask avec": "reported before"}, checks="success")
        code, annotations, _ = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(len(annotations), 1)
        self.assertTrue(
            annotations[0].startswith(
                "::warning title=Still broken%3A cask avec::Upstream: "
            )
        )

    def test_a_cleared_breakage_is_a_notice_and_leaves_the_report(self) -> None:
        self.role("agent", {"first-run.status": "0\n", "second-run.status": "0\n"})
        self.answer(
            last_report={
                "cask avec": "Upstream: Homebrew's cask avec no longer installs."
            },
            checks="success",
        )
        code, annotations, breakages = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(breakages, {})
        self.assertEqual(
            annotations,
            [
                (
                    "::notice title=Sets up again%3A cask avec::No longer broken: Upstream: Homebrew's cask avec no longer "
                    "installs."
                )
            ],
        )


if __name__ == "__main__":
    _ = unittest.main()
