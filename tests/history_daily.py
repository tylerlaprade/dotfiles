from __future__ import annotations

import json
import os
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast, final, override
from unittest.mock import patch

from scripts.sync import history_backup as history
from scripts.sync import settings_watch

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

REPOSITORY = Path(__file__).resolve().parents[1]
hosts = history.hosts


@final
class DailyTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        state = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for key, value in {
            "STATE": state,
            "CLOUD": state / "cloud",
            "REPO": state / "repo",
        }.items():
            self.enterContext(patch.object(history, key, value))

    def test_sync_starts_our_own_commands_by_full_path(self) -> None:
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        started: list[str] = re.findall(
            r'reported_step "[^"]+" (\S+)',
            (scripts / "sync/sync-dotfiles.sh").read_text(),
        )
        self.assertGreater(len(started), 0)
        ours = {path.name for path in (scripts / "bin").iterdir()}
        self.assertEqual(ours.intersection(started), set())

    def test_no_backup_waits_in_line_with_builds(self) -> None:
        sync = (REPOSITORY / "scripts/sync/sync-dotfiles.sh").read_text()
        started: list[str] = re.findall(
            r'reported_step "agent history[^"]*" (.+)', sync
        )
        self.assertEqual(len(started), 3)
        self.assertEqual([step for step in started if "heavy" in step], [])
        self.assertLess(
            sync.index('case "$ROLE" in'), sync.index('reported_step "tool upgrades"')
        )

    def test_personal_backup_reports_each_missed_night(self) -> None:
        (history.STATE / "air").touch()
        with (
            patch.object(subprocess, "call", return_value=255),
            self.no_rex(),
            self.assertRaises(SystemExit),
        ):
            history.personal("host")

    def no_rex(self) -> AbstractContextManager[object]:
        return patch.object(hosts, "hosts_called", return_value=[])

    def tools(self, *, local_answers: bool) -> Path:
        folder = history.STATE / "bin"
        folder.mkdir()
        calls = history.STATE / "calls"
        scripts = {
            "ssh": f"""#!/bin/bash
printf 'ssh %s\\n' "$*" >>{calls}
[[ $* == *ProxyCommand* ]] || exit {0 if local_answers else 255}
""",
            "rex": f"""#!{sys.executable}
import signal, socket, sys, time
from pathlib import Path
with open({str(calls)!r}, "a") as calls:
    print("rex", *sys.argv[1:], file=calls)
path = Path(sys.argv[-1].partition(":")[0])
listener = socket.socket(socket.AF_UNIX)
listener.bind(str(path))
listener.listen()
def close(*_):
    path.unlink()
    with open({str(calls)!r}, "a") as calls:
        print("rex closed", file=calls)
    sys.exit()
signal.signal(signal.SIGTERM, close)
while True:
    signal.pause()
""",
        }
        for name, body in scripts.items():
            (folder / name).write_text(body)
            (folder / name).chmod(0o755)
        self.enterContext(
            patch.dict(os.environ, {"PATH": f"{folder}:{os.environ['PATH']}"})
        )
        return calls

    def test_the_local_name_is_used_without_starting_rex(self) -> None:
        calls = self.tools(local_answers=True)
        with patch.object(history, "backup", return_value="b" * 64) as backup:
            history.personal("Some-Mac.local")
        backup.assert_called_once_with("air", "Some-Mac.local", history.SSH)
        self.assertNotIn("rex", calls.read_text())

    def test_an_unresolvable_local_name_goes_through_rex(self) -> None:
        calls = self.tools(local_answers=False)
        with (
            patch.object(hosts, "hosts_called", return_value=["Some Mac"]) as called,
            patch.object(history, "backup", return_value="b" * 64) as backup,
        ):
            history.personal("Some-Mac.local")
        called.assert_called_once_with("Some-Mac", local=True)
        ssh = cast("list[str]", backup.call_args.args[2])
        self.assertEqual(ssh[: len(history.SSH)], history.SSH)
        self.assertIn("-oHostKeyAlias=some-mac.local", ssh)
        said = calls.read_text().splitlines()
        self.assertTrue(
            said[1].startswith("rex -S Some Mac --autostart=false forward new"), said
        )
        self.assertTrue(said[1].endswith(":localhost:22"), said)
        self.assertIn(f"receive {'b' * 64}", said[-2])
        self.assertIn("ProxyCommand", said[-2])
        self.assertEqual(said[-1], "rex closed")
        self.assertFalse((history.STATE / "missed").exists())

    def test_restic_reads_the_rex_route_as_ssh_arguments(self) -> None:
        with (
            patch.object(history, "sources", return_value=[Path("/history")]),
            patch.object(
                subprocess,
                "check_output",
                return_value=json.dumps({"snapshot_id": "b" * 64}),
            ) as restic,
        ):
            history.backup("air", "host", ["-oOne=1", "-oProxyCommand=nc -U /a"])
        command = cast("list[str]", restic.call_args.args[0])
        option = command[command.index("-o") + 1]
        self.assertEqual(
            shlex.split(option.removeprefix("sftp.args=")),
            ["-oOne=1", "-oProxyCommand=nc -U /a"],
        )

    def test_a_missed_backup_is_retried_once(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=255) as call,
            self.no_rex(),
        ):
            with self.assertRaises(SystemExit):
                history.personal("host")
            self.assertTrue((history.STATE / "missed").exists())
            with self.assertRaises(SystemExit):
                history.retry("host")
            self.assertFalse((history.STATE / "missed").exists())
            tries = call.call_count
            history.retry("host")
            self.assertEqual(call.call_count, tries)

    def test_a_rex_failure_is_retried_too(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=255),
            patch.object(hosts, "hosts_called", side_effect=hosts.HostError("no Rex")),
            self.assertRaises(hosts.HostError),
        ):
            history.personal("host")
        self.assertTrue((history.STATE / "missed").exists())

    def test_a_reached_backup_leaves_nothing_to_retry(self) -> None:
        (history.STATE / "missed").touch()
        self.tools(local_answers=True)
        with patch.object(history, "backup", return_value="b" * 64):
            history.personal("host")
        self.assertFalse((history.STATE / "missed").exists())

    def test_the_settings_run_retries_only_a_miss_hours_old(self) -> None:
        script = (REPOSITORY / "scripts/sync/sync-dotfiles.sh").read_text()
        found: list[str] = re.findall(
            r"^missed_backup_is_due\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL
        )
        self.assertEqual(len(found), 1)
        missed = history.STATE / ".local/state/history-restic/missed"
        missed.parent.mkdir(parents=True)

        def due() -> bool:
            command = f"{found[0]}\nmissed_backup_is_due"
            return (
                subprocess.run(
                    ["/bin/bash", "-c", command],
                    env={"HOME": str(history.STATE), "PATH": "/usr/bin:/bin"},
                    check=False,
                ).returncode
                == 0
            )

        self.assertFalse(due())
        missed.touch()
        self.assertFalse(due())
        hours_ago = time.time() - 4 * 60 * 60
        os.utime(missed, (hours_ago, hours_ago))
        self.assertTrue(due())

    def test_the_settings_run_also_starts_each_evening(self) -> None:
        job = cast(
            "dict[str, object]", plistlib.loads(settings_watch.TEMPLATE.read_bytes())
        )
        self.assertEqual(job["StartCalendarInterval"], {"Hour": 20, "Minute": 0})

    def test_air_success_updates_pro_only_after_backup(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=0),
            patch.object(history, "backup", return_value="b" * 64) as backup,
            patch.object(subprocess, "check_call") as remote,
        ):
            history.personal("host")
            backup.assert_called_once_with("air", "host", history.SSH)
            remote.assert_called_once_with(
                [
                    "ssh",
                    *history.SSH,
                    "host",
                    ".local/share/dotfiles/current/scripts/sync/history_backup.py",
                    "receive",
                    "b" * 64,
                ]
            )

    def test_overdue_offline_backup_fails(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=255),
            self.no_rex(),
            self.assertRaisesRegex(SystemExit, "overdue"),
        ):
            history.personal("host")

    def test_retry_then_fail(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=0),
            patch.object(
                history,
                "backup",
                side_effect=subprocess.CalledProcessError(1, "restic"),
            ) as backup,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            history.personal("host")
        self.assertEqual(backup.call_count, 2)
        self.assertFalse((history.STATE / "air").exists())

    def test_no_upload_below_reserve(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=history.RESERVE),
            patch.object(subprocess, "check_call"),
            self.assertRaisesRegex(SystemExit, "200 GB"),
        ):
            history.publish()
        self.assertFalse(history.CLOUD.exists())

    def fixture(self) -> None:
        for name in ("config", "keys/", "data/aa/", "index/", "snapshots/"):
            path = history.REPO / (name + "a" * 64 if name.endswith("/") else name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"sample")

    def test_existing_objects_are_not_replaced(self) -> None:
        self.fixture()
        history.CLOUD.mkdir()
        config = history.CLOUD / "config"
        config.write_bytes(b"old")
        seen: list[str] = []

        def observe(files: list[Path]) -> None:
            seen.append(files[0].parts[0])

        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call") as check,
            patch.object(history, "enable_downloads") as enable,
            patch.object(history, "evict") as evict,
            patch.object(
                history,
                "confirm",
                side_effect=observe,
            ),
        ):
            history.publish()
            self.assertEqual(seen, ["config", "keys", "data", "index", "snapshots"])
            self.assertEqual(config.read_bytes(), b"old")
            self.assertTrue((history.CLOUD / "snapshots" / ("a" * 64)).exists())
            history.publish()
            self.assertEqual(check.call_count, 3)
            enable.assert_called_once()
            self.assertEqual(evict.call_count, 2)

    def test_stale_quota_cannot_spend_reserve(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=history.RESERVE + 12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm"),
            self.assertRaises(SystemExit),
        ):
            history.publish()
        self.assertFalse((history.CLOUD / "snapshots").exists())
        self.assertFalse((history.STATE / "published").exists())

    def test_unconfirmed_files_never_advance_publication(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm", side_effect=TimeoutError),
            patch.object(history, "evict") as evict,
            self.assertRaises(TimeoutError),
        ):
            history.publish()
        self.assertFalse((history.STATE / "published").exists())
        evict.assert_not_called()

    def test_air_after_inventory_gets_one_extra_publish(self) -> None:
        self.fixture()
        late = "b" * 64
        first = "a" * 64
        history.stamp("pro", first)

        def arrival(files: list[Path]) -> None:
            if files[0].parts[0] == "data":
                (history.REPO / "snapshots" / late).write_bytes(b"new")
                history.stamp("air", late)

        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm", side_effect=arrival),
            patch.object(history, "enable_downloads"),
            patch.object(history, "evict") as evict,
        ):
            history.publish()
            receipt = history.STATE / "published"
            self.assertEqual(receipt.read_text(), first)
            self.assertFalse((history.CLOUD / "snapshots" / late).exists())
            history.publish(late)
            history.publish(late)
            self.assertEqual(set(receipt.read_text().split()), {first, late})
            self.assertEqual(evict.call_count, 2)
            self.assertEqual((history.CLOUD / "snapshots" / late).read_bytes(), b"new")
