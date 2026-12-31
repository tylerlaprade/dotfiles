import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import review_steps as review


class ReviewTest(unittest.TestCase):
    def test_resume_after_failed_check(self) -> None:
        calls: list[str] = []

        def first() -> bool:
            calls.append("first")
            return True

        def second() -> bool:
            calls.append("second")
            return calls.count("second") > 1

        job = review.Job(
            "test",
            "Example",
            "Why",
            (
                review.Step("One", first, "Retry one"),
                review.Step("Two", second, "Retry two"),
            ),
        )
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(review, "STATE", Path(folder)),
        ):
            with (
                patch.object(review, "prompt", side_effect=[True, True, SystemExit]),
                self.assertRaises(SystemExit),
            ):
                review.run(job)
            self.assertFalse(review.finished(job))
            with patch.object(review, "prompt", return_value=True):
                review.run(job)
            self.assertTrue(review.finished(job))
        self.assertEqual(calls, ["first", "second", "second"])

    def test_audio_requires_every_handler(self) -> None:
        expected = review.audio_types()
        self.assertEqual(len(expected), 5)
        with patch.object(
            review, "handlers", return_value=dict(list(expected.items())[1:])
        ):
            self.assertFalse(review.quicktime_ready())
        with patch.object(review, "handlers", return_value=expected):
            self.assertTrue(review.quicktime_ready())

    def test_restart_replaces_only_our_restored_shell(self) -> None:
        tabs = review.Tabs("rex")
        job = review.PRO[0]
        view = {"session_id": "review", "label": job.title, "focused_block_id": "step"}
        with (
            patch.object(
                review.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps(view)
                ),
            ),
            patch.object(tabs, "call") as call,
        ):
            call.return_value = (
                '{"child":{"name":"zsh"},"foreground":{"name":"editor"}}'
            )
            tabs.retire_shell(job, "window", "step")
            self.assertEqual(call.call_count, 1)
            tabs.retire_shell(job, "window", "other")
            self.assertEqual(call.call_count, 1)
            call.return_value = '{"child":{"name":"zsh"},"foreground":{"name":"zsh"}}'
            tabs.retire_shell(job, "window", "step")
            call.assert_called_with("block", "close", "step")

    def test_closed_job_sleeps_until_tomorrow_or_restart(self) -> None:
        job = review.PRO[0]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(review, "STATE", Path(folder)),
            patch.object(
                review.Tabs, "call", return_value='{"instance_id":"first"}'
            ) as status,
            patch.object(
                review.Tabs, "open_step", return_value=("window", "block")
            ) as opened,
            patch.object(
                review.subprocess,
                "run",
                side_effect=[subprocess.CompletedProcess([], 0), SystemExit],
            ),
            patch.object(review.time, "sleep", side_effect=SystemExit) as sleep,
        ):
            with self.assertRaises(SystemExit):
                review.watch("rex", (job,))
            opened.assert_called_once_with(job)
            sleep.assert_called_once()
            with self.assertRaises(SystemExit):
                review.watch("rex", (job,))
            opened.assert_called_once_with(job)
            status.return_value = '{"instance_id":"next"}'
            with self.assertRaises(SystemExit):
                review.watch("rex", (job,))
            self.assertEqual(opened.call_count, 2)
