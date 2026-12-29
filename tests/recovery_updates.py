from __future__ import annotations

import runpy
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING, cast, override
from unittest.mock import Mock, patch

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FunctionType

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/check-recovery-updates.py"


class RecoveryUpdatesTest(unittest.TestCase):
    def test_codex_policy_during_worker_trial(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        function = cast("FunctionType", namespace["collect"])
        collect = cast(
            "Callable[[], tuple[list[object], set[str], list[str]]]", function
        )
        command = Mock(return_value="codex-cli 1.23.4")
        fetch = Mock(return_value="  First line\nSecond line\n")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            setup = root / "scripts/setup"
            setup.mkdir(parents=True)
            (setup / "codex-worker-until").write_text("100")
            (setup / "codex-worker.config.toml").write_text(
                '[auto_review]\npolicy = """First line\nSecond line\n\n## Worker additions\nLocal rule"""'
            )
            clock = Mock(return_value=99)
            with (
                patch.object(Path, "home", return_value=root),
                patch.dict(
                    function.__globals__,
                    {
                        "ROOT": root,
                        "bundle": Mock(return_value={}),
                        "command": command,
                        "fetch": fetch,
                        "time": clock,
                    },
                ),
            ):
                self.assertEqual(collect(), ([], {"Codex"}, []))
                command.assert_called_once_with(
                    str(root / ".local/bin/codex"), "--version"
                )
                fetch.assert_called_once_with(
                    "https://raw.githubusercontent.com/openai/codex/rust-v1.23.4/"
                    "codex-rs/prompts/templates/guardian/policy.md"
                )
                fetch.return_value = "First line\n Second line"
                drift, observed, errors = collect()
                self.assertEqual(len(drift), 1)
                self.assertEqual(observed, {"Codex"})
                self.assertEqual(errors, [])
                self.assertEqual(collect()[0], drift)
                fetch.return_value = "Revised policy"
                self.assertNotEqual(collect()[0], drift)
                fetch.return_value = " "
                self.assertIn("empty", collect()[2][0])
                fetch.side_effect = OSError("offline")
                self.assertEqual(
                    collect(), ([], set(), ["Codex worker policy: offline"])
                )
                clock.return_value = 100
                command.reset_mock()
                findings, _, errors = collect()
                self.assertEqual(findings, [])
                self.assertEqual(errors, [])
                command.assert_not_called()

    def test_daily_trial_cleanup_records_denials_before_expiring_profiles(self) -> None:
        sync = (SCRIPT.parent / "sync-dotfiles.sh").read_text()
        self.assertIn('reported_step "Codex worker profiles" finish_worker_trial', sync)
        body = sync.split("finish_worker_trial() {", 1)[1].split("\n}", 1)[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            setup = root / "scripts/setup"
            setup.mkdir(parents=True)
            (root / "scripts/bin").mkdir()
            for script in ("agent-sweep", "probe-purge"):
                file = root / "scripts/bin" / script
                file.write_text(
                    f'#!/bin/bash\necho "{script} $*" >> "$HOME/log"\n'
                    + ("exit ${sweep:-0}\n" if script == "agent-sweep" else "")
                )
                file.chmod(0o755)
            codex = root / ".codex"
            codex.mkdir()
            profile = codex / "worker-probe.config.toml"
            deadline = setup / "codex-worker-until"

            def daily(sweep: int = 0) -> list[str]:
                log = root / "log"
                log.write_text("")
                result = subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        "finish_worker_trial() {" + body + "\n}\nfinish_worker_trial",
                    ],
                    env={"HOME": folder, "SNAPSHOT": folder, "sweep": str(sweep)},
                    check=False,
                )
                self.assertEqual(result.returncode, sweep)
                return log.read_text().splitlines()

            deadline.write_text("1\n")
            self.assertEqual(daily(), [])
            profile.symlink_to(setup / "codex-worker.config.toml")
            deadline.write_text("4102444800\n")
            self.assertEqual(daily(), [])
            deadline.write_text("1\n")
            self.assertEqual(daily(1), ["agent-sweep --auto-mode"])
            self.assertEqual(
                daily(),
                [
                    "agent-sweep --auto-mode",
                    "probe-purge --expire-codex-worker-profiles",
                ],
            )

    def test_report_once_and_report_an_issue_change(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        function = cast("FunctionType", namespace["run"])
        globals_: dict[str, object] = function.__globals__
        run = cast("Callable[..., int]", function)
        finding = cast("Callable[..., object]", namespace["Finding"])
        first = finding("issue", "First version of the issue", "open")
        changed = finding("issue", "Issue now closed", "closed")
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state.json"
            with patch.dict(globals_, {"STATE": state}), patch("builtins.print"):
                with patch.dict(
                    globals_,
                    {"collect": lambda: ([first], set(), []), "report": self.fail},
                ):
                    self.assertEqual(run(dry_run=True), 0)
                    self.assertFalse(state.exists())
                with patch.dict(
                    globals_,
                    {
                        "collect": lambda: (
                            [first],
                            set(),
                            ["feed temporarily unavailable"],
                        )
                    },
                ):
                    published: list[object] = []
                    with patch.dict(globals_, {"report": published.extend}):
                        self.assertEqual(run(dry_run=False), 1)
                        self.assertEqual(published, [first])
                        self.assertEqual(run(dry_run=False), 1)
                        self.assertEqual(published, [first])
                    with patch.dict(
                        globals_,
                        {
                            "collect": lambda: ([changed], set(), []),
                            "report": published.extend,
                        },
                    ):
                        self.assertEqual(run(dry_run=False), 0)
                        self.assertEqual(published, [first, changed])
                with patch.dict(globals_, {"collect": self.fail, "report": self.fail}):
                    self.assertEqual(run(dry_run=False), 0)

    def test_a_release_regression_returns_once_after_a_confirmed_fix(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        function = cast("FunctionType", namespace["run"])
        globals_: dict[str, object] = function.__globals__
        run = cast("Callable[..., int]", function)
        check = cast("Callable[..., object]", namespace["Check"])
        finding = cast("Callable[..., object]", namespace["Finding"])
        release = cast("Callable[..., object]", namespace["Release"])
        match = cast("Callable[..., list[object]]", namespace["release_findings"])
        issue = finding("anthropics/claude-code/issues/107169", "Draft loss", "open")
        hex_risk = finding("Hex/audio", "Audio loss", "audio")
        fix = release(
            (2429,),
            "build 2429",
            "https://example.test/rex-release",
            ["Rex no longer crashes when a tailnet host fails to connect."],
        )
        risk = match("Rex", "build 2338", (2338,), [fix])
        self.assertEqual(len(risk), 1)

        def unavailable() -> list[object]:
            raise OSError("feed temporarily unavailable")

        published: list[list[object]] = []
        observations = [
            (2338, False, False, 0, 1),
            (2338, False, False, 0, 1),
            (2429, True, False, 1, 1),
            (2338, False, False, 0, 1),
            (2429, False, True, 1, 1),
            (2338, True, False, 1, 1),
            (2338, False, False, 0, 2),
            (2338, False, False, 0, 2),
        ]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("builtins.print"),
            patch.dict(globals_, {"report": published.append}),
        ):
            state = Path(folder) / "state.json"
            with patch.dict(globals_, {"STATE": state}):
                for day, (
                    build,
                    missing_releases,
                    missing_hex,
                    result,
                    total,
                ) in enumerate(observations):
                    releases = match("Rex", f"build {build}", (build,), [fix])
                    checks = [
                        check(
                            "Rex releases",
                            unavailable
                            if missing_releases
                            else lambda releases=releases: releases,
                            "Rex",
                        ),
                        check(
                            "Hex releases",
                            unavailable if missing_hex else lambda: [hex_risk],
                            "Hex",
                        ),
                        check("Claude draft issue", lambda: [issue]),
                    ]
                    now = datetime(2026, 12, 16, 12, tzinfo=UTC) + timedelta(days=day)
                    clock = Mock(now=Mock(return_value=now))
                    with (
                        self.subTest(day=day),
                        patch.dict(
                            globals_,
                            {"checks": lambda checks=checks: checks, "datetime": clock},
                        ),
                    ):
                        self.assertEqual(run(dry_run=False), result)
                        self.assertEqual(len(published), total)
        self.assertEqual(published, [[*risk, hex_risk, issue], risk])

    def test_a_page_that_fails_once_is_asked_again(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        fetch = cast("Callable[[str], str]", namespace["fetch"])
        statuses = [200, 503]

        class Page(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(statuses.pop())
                self.end_headers()
                _ = self.wfile.write(b"releases")

            @override
            def log_message(self, format: str, *args: object) -> None:
                pass

        with HTTPServer(("127.0.0.1", 0), Page) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            page = fetch(f"http://127.0.0.1:{server.server_port}")
            server.shutdown()
        self.assertEqual(page, "releases")
        self.assertEqual(statuses, [])

    def test_rex_builds_follow_feed_and_macos_version(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        rex = cast("Callable[..., object]", namespace["rex_releases"])
        findings = cast("Callable[..., list[object]]", namespace["release_findings"])
        feed = """
<item><sparkle:version>2500</sparkle:version><sparkle:minimumSystemVersion>27.0</sparkle:minimumSystemVersion></item>
<item><sparkle:version>2420</sparkle:version><sparkle:minimumSystemVersion>15.0</sparkle:minimumSystemVersion></item>
<item><sparkle:version>2429</sparkle:version><sparkle:minimumSystemVersion>15.0</sparkle:minimumSystemVersion></item>
"""
        page = """
<article><h2><a href="#mac-preview">Preview</a><span>Build 2500</span></h2>
<ul><li>Fixed losing unsent drafts</li></ul></article>
<article><h2><a href="#mac-preview-3">Rex preview</a><span>Build 2420</span></h2>
<ul><li>Fix: Rex no longer crashes when a tailnet host has been failing to connect for a long time.</li></ul></article>
<article><h2><a href="#mac-1.0.1">Rex 1.0.1</a><span>Build 2429</span></h2>
<ul><li>Fix: Rex no longer crashes when a tailnet host has been failing to connect for a long time.</li></ul></article>
"""
        eligible = rex(feed, page, (15, 8))
        self.assertEqual(len(findings("Rex", "build 2338", (2338,), eligible)), 1)
        self.assertEqual(findings("Rex", "build 2429", (2429,), eligible), [])
        with self.assertRaisesRegex(ValueError, "does not include the latest"):
            rex(feed, "", (15, 8))

    def test_loss_keywords_skip_unrelated_platforms_and_updates(self) -> None:
        namespace: dict[str, object] = runpy.run_path(str(SCRIPT))
        relevant = cast("Callable[[str], bool]", namespace["recoverable_change"])
        self.assertTrue(
            relevant(
                "Fixed a resumed session running an edit again after Claude Code crashed."
            )
        )
        self.assertTrue(
            relevant("Keep dictation audio that would be lost during a restart.")
        )
        self.assertFalse(relevant("Windows: Fixed dictation records being dropped."))
        self.assertFalse(relevant("Copy files that you drop on the terminal."))
        self.assertFalse(relevant("Bug fixes and reliability improvements."))
