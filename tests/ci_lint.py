"""Runs scripts/ci/lint.sh with stand-ins for ruff and pyrefly, scripts/ci/shell-lint.sh with the real ShellCheck, and
reads the scripts and workflows that lead to both."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
STAND_IN = """#!/bin/bash
echo "${0##*/} $* in ${PWD##*/}" >> "$LINT_LOG"
[[ ${FAIL_ON:-} == "${0##*/} $*" ]] && exit 1
exit 0
"""


@final
class LintTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = root / "checkout"
        (self.checkout / "scripts/ci").mkdir(parents=True)
        (self.checkout / ".agents/skills/recall").mkdir(parents=True)
        (self.checkout / ".config/biome").mkdir(parents=True)
        (self.checkout / ".config/hex").mkdir(parents=True)
        (self.checkout / "claude-plugins/sent-time").mkdir(parents=True)
        _ = shutil.copy(
            REPOSITORY / "scripts/ci/lint.sh", self.checkout / "scripts/ci/lint.sh"
        )
        tools = root / "tools"
        tools.mkdir()
        for name in ("ruff", "pyrefly", "biome"):
            _ = (tools / name).write_text(STAND_IN)
            (tools / name).chmod(0o755)
        self.log = root / "log"
        self.environment = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "LINT_LOG": str(self.log),
        }

    def run_lint(self, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.checkout / "scripts/ci/lint.sh"],
            check=False,
            capture_output=True,
            text=True,
            env={**self.environment, **environment},
        )

    def test_ruff_checks_and_format_checks_the_whole_repository(self) -> None:
        ran = self.run_lint()
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(
            self.log.read_text().splitlines(),
            [
                f"ruff check . in {self.checkout.name}",
                f"ruff format --check . in {self.checkout.name}",
                f"pyrefly check in {self.checkout.name}",
                "pyrefly check in recall",
                "biome check --error-on-warnings ../opencode/plugins in biome",
                "biome check --config-path=../biome/biome.jsonc --error-on-warnings . in hex",
                "biome check --error-on-warnings . in sent-time",
            ],
        )

    def test_the_actual_biome_policy_rejects_unhandled_work_and_missing_cases(
        self,
    ) -> None:
        config = self.checkout / "biome.jsonc"
        _ = config.write_text(
            json.dumps({"extends": [str(REPOSITORY / ".config/biome/biome.jsonc")]})
        )
        fixture = self.checkout / "operations.ts"
        _ = fixture.write_text("""
import { spawn } from "node:child_process";
declare const send: () => Promise<void>;
spawn("example");
declare const result: "saved" | "pending";
send();
if (send()) { throw new Error("unfinished"); }
switch (result) {
  case "saved": break;
  default: throw new Error("unknown");
}
""")
        result = subprocess.run(
            ["biome", "lint", "--error-on-warnings", fixture.name],
            cwd=self.checkout,
            env={**os.environ, "RAYON_NUM_THREADS": "2"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        for rule in (
            "noNodejsModules",
            "noFloatingPromises",
            "noMisusedPromises",
            "useExhaustiveSwitchCases",
        ):
            self.assertIn(rule, result.stderr)

    def test_a_failed_format_check_stops_the_lint(self) -> None:
        ran = self.run_lint(FAIL_ON="ruff format --check .")
        self.assertEqual(ran.returncode, 1)
        self.assertNotIn("pyrefly", self.log.read_text())

    def test_both_workflows_reach_both_lints_through_the_quick_checks(self) -> None:
        for name in ("checks.yml", "checks-commit.yml"):
            workflow = (REPOSITORY / ".github/workflows" / name).read_text()
            self.assertIn("run: scripts/ci/linux-checks.sh", workflow)
        checks = (REPOSITORY / "scripts/ci/linux-checks.sh").read_text()
        self.assertIn("if ! scripts/ci/quick-checks.sh; then\n", checks)
        quick_checks = (REPOSITORY / "scripts/ci/quick-checks.sh").read_text()
        self.assertIn("\nscripts/ci/lint.sh || failed=1\n", quick_checks)
        self.assertIn("\nscripts/ci/shell-lint.sh &\n", quick_checks)
        self.assertIn('\nwait "$shell_lint" || failed=1\n', quick_checks)


@final
class ShellLintTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.checkout = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.script = self.checkout / "scripts/ci/shell-lint.sh"
        self.script.parent.mkdir(parents=True)
        _ = shutil.copy(REPOSITORY / "scripts/ci/shell-lint.sh", self.script)
        _ = shutil.copy(REPOSITORY / ".shellcheckrc", self.checkout)
        _ = subprocess.run(["git", "init", "--quiet", self.checkout], check=True)

    def lint_with(self, first_line: str) -> subprocess.CompletedProcess[str]:
        (self.checkout / "a script").write_text(f"{first_line}\nrm $unquoted\n")
        _ = subprocess.run(["git", "-C", self.checkout, "add", "--all"], check=True)
        return subprocess.run(
            [self.script], check=False, capture_output=True, text=True
        )

    def test_a_finding_in_any_script_shellcheck_reads_fails_the_lint(self) -> None:
        for first_line in (
            "#!/bin/bash",
            "#!/bin/sh",
            "#!/usr/bin/env bash",
            "# shellcheck shell=bash",
        ):
            with self.subTest(first_line):
                linted = self.lint_with(first_line)
                self.assertNotEqual(linted.returncode, 0)
                self.assertIn("SC2086", linted.stdout)

    def test_a_zsh_script_is_left_out(self) -> None:
        linted = self.lint_with("#!/bin/zsh")
        self.assertEqual(linted.returncode, 0, linted.stdout + linted.stderr)


if __name__ == "__main__":
    _ = unittest.main()
