from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import IO, Protocol, cast, override
from unittest import mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import hosts
import mac_in_use

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "share-file.py"
PRO = "Tylers-MacBook-Pro"
AIR = "Tylers-MacBook-Air"
INBOX = ".local/state/share-file/inbox"
HERE = "Tylers-MacBook-Pro"
REMOTE_HOME = "/Users/remote"
ONE_DIGEST = hashlib.sha256(b"one").hexdigest()


WAIT_ENDS_AT_THE_SECOND_PAUSE = """
import signal, time
start_timer, pause = signal.setitimer, time.sleep
pauses = []
def end_at_the_second_pause(_):
    pauses.append(1)
    if len(pauses) == 2:
        signal.raise_signal(signal.SIGALRM)
signal.setitimer = lambda *_: None
time.sleep = end_at_the_second_pause
"""


RUN_THEN_PRINT_POLICY = """
import contextlib, ctypes, io, runpy, sys
libc = ctypes.CDLL(None)
materialize_evicted, process, off = 3, 0, 1
names = {1: "off", 2: "on"}
libc.setiopolicy_np(materialize_evicted, process, off)
before = libc.getiopolicy_np(materialize_evicted, process)
script = sys.argv.pop()
with contextlib.suppress(SystemExit), contextlib.redirect_stderr(io.StringIO()):
    runpy.run_path(script, run_name="__main__")
after = libc.getiopolicy_np(materialize_evicted, process)
print(f"{names[before]}, then {names[after]}")
"""


class ShareFileScript(Protocol):
    ICLOUD_DRIVE: Path
    STATE: Path
    PORT: int
    Preview: type[BaseHTTPRequestHandler]
    PREPARE_INBOX: str
    CHECK_ARRIVAL: str

    def main(self) -> int: ...


def load_script() -> ShareFileScript:
    spec = spec_from_file_location("share_file", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("ShareFileScript", module)


def mac(host_name: str, idle_seconds: int, remote: str | None) -> mac_in_use.Mac:
    return mac_in_use.Mac(
        mac_in_use.Probe(host_name, idle_seconds * 1_000_000_000), remote
    )


class ShareFileTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.script = load_script()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.script.ICLOUD_DRIVE = self.root / "iCloud"
        self.script.STATE = self.root / "state"
        self.script.ICLOUD_DRIVE.mkdir()
        self.enterContext(
            mock.patch.object(self.script, "start_service", self.start_service)
        )
        self.server: ThreadingHTTPServer | None = None
        self.sources = self.root / "work"
        self.sources.mkdir()
        self.session_terminal = "block:abc"
        self.session_failure = ""
        self.remote_commands: list[tuple[str, list[str]]] = []
        self.remote_output = f"{REMOTE_HOME}\n"
        self.copies: list[tuple[str, Path, str]] = []
        self.copy_failure = ""
        self.survey = mac_in_use.Survey([mac(PRO, 1, None)], [])
        self.arrival = "arrived\n"
        for name, replacement in (
            ("locate", self.locate),
            ("run_remote", self.run_remote),
            ("copy_to", self.copy_to),
            ("this_host", lambda: HERE),
        ):
            self.enterContext(mock.patch.object(self.script, name, replacement))
        self.enterContext(mock.patch.object(mac_in_use, "survey", self.current_survey))

    def start_service(self) -> None:
        if self.server is None:
            self.server = self.enterContext(
                ThreadingHTTPServer(("127.0.0.1", 0), self.script.Preview)
            )
            self.script.PORT = self.server.server_port
            worker = threading.Thread(target=self.server.serve_forever, args=(0.01,))
            worker.start()
            self.addCleanup(worker.join)
            self.addCleanup(self.server.shutdown)

    def current_survey(self) -> mac_in_use.Survey:
        return self.survey

    def locate(self, who: str) -> str:
        if self.session_failure != "":
            raise hosts.HostError(self.session_failure)
        _ = who
        return self.session_terminal

    def run_remote(self, host: str, command: list[str]) -> str:
        self.remote_commands.append((host, command))
        if self.script.CHECK_ARRIVAL in command:
            return self.arrival
        return self.remote_output

    def copy_to(self, host: str, source: Path, destination: str) -> None:
        if self.copy_failure != "":
            raise hosts.HostError(self.copy_failure)
        self.copies.append((host, source, destination))

    def source(self, name: str, content: str, folder: str = "") -> Path:
        directory = self.sources / folder
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        _ = path.write_text(content)
        return path

    def share(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["share-file", *arguments]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                status = self.script.main()
            except SystemExit as exit_request:
                status = exit_request.code if isinstance(exit_request.code, int) else 2
        return status, out.getvalue(), err.getvalue()

    def shared_folder(self) -> Path:
        return self.script.ICLOUD_DRIVE / "From agents"

    def shared_names(self) -> list[str]:
        return sorted(
            path.name for path in self.shared_folder().iterdir() if path.is_file()
        )


class ForAnAgentTest(ShareFileTestCase):
    def test_a_session_on_this_mac_gets_the_path_and_nothing_is_copied(self) -> None:
        report = self.source("report.pdf", "one")
        status, out, _ = self.share(str(report), "builder")
        self.assertEqual(status, 0)
        self.assertEqual(out.strip(), str(report.resolve()))
        self.assertEqual(self.copies, [])
        self.assertEqual(self.remote_commands, [])

    def test_a_relative_path_is_printed_in_full(self) -> None:
        self.source("report.pdf", "one")
        previous = Path.cwd()
        os.chdir(self.sources)
        try:
            _, out, _ = self.share("report.pdf", "builder")
        finally:
            os.chdir(previous)
        self.assertEqual(out.strip(), str((self.sources / "report.pdf").resolve()))

    def test_a_session_on_another_mac_gets_a_copy_there_and_its_path(self) -> None:
        self.session_terminal = "block:abc@air"
        report = self.source("report.pdf", "one")
        status, out, _ = self.share(str(report), "builder")
        self.assertEqual(status, 0)
        (host, source, destination) = self.copies[0]
        self.assertEqual((host, source), ("air", report))
        self.assertTrue(destination.startswith(f"{REMOTE_HOME}/{INBOX}/"))
        self.assertTrue(destination.endswith("/report.pdf"))
        self.assertEqual(out.strip(), destination)

    def test_the_inbox_is_prepared_on_that_mac_before_the_copy(self) -> None:
        self.session_terminal = "block:abc@air"
        _ = self.share(str(self.source("report.pdf", "one")), "builder")
        self.assertEqual([host for host, _ in self.remote_commands], ["air"])
        self.assertIn(self.script.PREPARE_INBOX, self.remote_commands[0][1])

    def test_sharing_the_same_file_again_goes_to_the_same_place(self) -> None:
        self.session_terminal = "block:abc@air"
        report = self.source("report.pdf", "one")
        _ = self.share(str(report), "builder")
        _ = self.source("report.pdf", "two")
        _ = self.share(str(report), "builder")
        self.assertEqual(self.copies[0][2], self.copies[1][2])

    def test_a_different_file_with_the_same_name_goes_to_a_different_place(
        self,
    ) -> None:
        self.session_terminal = "block:abc@air"
        _ = self.share(str(self.source("report.pdf", "one", "a")), "builder")
        _ = self.share(str(self.source("report.pdf", "two", "b")), "builder")
        self.assertNotEqual(self.copies[0][2], self.copies[1][2])
        self.assertEqual(Path(self.copies[0][2]).name, Path(self.copies[1][2]).name)

    def test_a_failed_copy_prints_no_path_and_exits_one(self) -> None:
        self.session_terminal = "block:abc@air"
        self.copy_failure = "air did not answer"
        status, out, err = self.share(str(self.source("report.pdf", "one")), "builder")
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("air did not answer", err)

    def test_an_unreachable_mac_fails_before_any_copy(self) -> None:
        self.session_terminal = "block:abc@air"

        def refuse(_host: str, _command: list[str]) -> str:
            raise hosts.HostError("air did not answer")

        with mock.patch.object(self.script, "run_remote", refuse):
            status, out, err = self.share(
                str(self.source("report.pdf", "one")), "builder"
            )
        self.assertEqual((status, out), (1, ""))
        self.assertEqual(self.copies, [])
        self.assertIn("air did not answer", err)

    def test_a_session_that_cannot_be_found_exits_one_with_the_reason(self) -> None:
        self.session_failure = "No terminal runs a session named builder"
        status, out, err = self.share(str(self.source("report.pdf", "one")), "builder")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("No terminal runs a session named builder", err)

    def test_a_folder_on_this_mac_is_shared_by_its_path(self) -> None:
        folder = self.sources / "shots"
        folder.mkdir()
        _ = (folder / "one.png").write_bytes(b"x")
        _, out, _ = self.share(str(folder), "builder")
        self.assertEqual(out.strip(), str(folder.resolve()))

    def test_a_folder_for_another_mac_travels_as_one_zip(self) -> None:
        self.session_terminal = "block:abc@air"
        folder = self.sources / "shots"
        folder.mkdir()
        _ = (folder / "one.png").write_bytes(b"x")
        sent: list[bool] = []

        def copy(host: str, source: Path, destination: str) -> None:
            sent.append(source.suffix == ".zip" and source.is_file())
            self.copies.append((host, source, destination))

        with mock.patch.object(self.script, "copy_to", copy):
            status, out, _ = self.share(str(folder), "builder")
        self.assertEqual((status, sent), (0, [True]))
        self.assertTrue(out.strip().endswith("/shots.zip"))

    def test_a_missing_file_is_refused_before_anything_else(self) -> None:
        status, out, err = self.share(str(self.sources / "nope.pdf"), "builder")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("nope.pdf", err)


class ForTylerTest(ShareFileTestCase):
    def test_pending_icloud_still_gives_a_browser_link(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 1, None)], ["air"])
        status, out, _ = self.share(str(self.source("song.wav", "one")), "tyler")
        self.assertEqual(status, 3)
        self.assertRegex(out, r"http://localhost:\d+/[a-f0-9]{32}\b")

    def test_the_file_lands_in_icloud_drive_under_its_own_name(self) -> None:
        report = self.source("Quarterly report.pdf", "one")
        status, out, _ = self.share(str(report), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["Quarterly report.pdf"])
        self.assertEqual(
            (self.shared_folder() / "Quarterly report.pdf").read_text(), "one"
        )
        self.assertIn("Quarterly report.pdf", out)
        self.assertIn("iCloud Drive", out)
        self.assertIn("From agents", out)

    def test_the_words_to_tell_him_come_after_the_label(self) -> None:
        _, out, _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        told = [line for line in out.splitlines() if line.startswith("Tell Tyler: ")]
        self.assertEqual(len(told), 1)
        self.assertIn("report.pdf is in iCloud Drive", told[0])

    def test_several_files_are_named_in_one_telling(self) -> None:
        first = self.source("a.mp3", "1")
        second = self.source("b.mp3", "2")
        status, out, _ = self.share(str(first), str(second), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["a.mp3", "b.mp3"])
        told = [line for line in out.splitlines() if line.startswith("Tell Tyler: ")]
        self.assertEqual(len(told), 1)
        self.assertIn("a.mp3", told[0])
        self.assertIn("b.mp3", told[0])

    def test_sharing_it_again_updates_the_file_and_leaves_no_copy(self) -> None:
        report = self.source("report.pdf", "one")
        _ = self.share(str(report), "tyler")
        _ = self.source("report.pdf", "two")
        status, _, _ = self.share(str(report), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["report.pdf"])
        self.assertEqual((self.shared_folder() / "report.pdf").read_text(), "two")

    def test_a_different_file_with_the_same_name_is_saved_beside_it_and_said(
        self,
    ) -> None:
        _ = self.share(str(self.source("report.pdf", "one", "a")), "tyler")
        status, out, _ = self.share(str(self.source("report.pdf", "two", "b")), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["report 2.pdf", "report.pdf"])
        self.assertEqual((self.shared_folder() / "report.pdf").read_text(), "one")
        self.assertEqual((self.shared_folder() / "report 2.pdf").read_text(), "two")
        self.assertIn("different file", out)
        self.assertIn("report 2.pdf", out)

    def test_sharing_that_second_file_again_updates_report_2(self) -> None:
        _ = self.share(str(self.source("report.pdf", "one", "a")), "tyler")
        second = self.source("report.pdf", "two", "b")
        _ = self.share(str(second), "tyler")
        _ = self.source("report.pdf", "three", "b")
        _ = self.share(str(second), "tyler")
        self.assertEqual(self.shared_names(), ["report 2.pdf", "report.pdf"])
        self.assertEqual((self.shared_folder() / "report 2.pdf").read_text(), "three")

    def test_a_copy_he_changed_is_never_overwritten(self) -> None:
        report = self.source("report.pdf", "one")
        _ = self.share(str(report), "tyler")
        _ = (self.shared_folder() / "report.pdf").write_text("his notes")
        _ = self.source("report.pdf", "two")
        _, out, _ = self.share(str(report), "tyler")
        self.assertEqual((self.shared_folder() / "report.pdf").read_text(), "his notes")
        self.assertEqual((self.shared_folder() / "report 2.pdf").read_text(), "two")
        self.assertIn("different file", out)

    def test_the_same_bytes_already_there_are_left_alone_and_said(self) -> None:
        report = self.source("report.pdf", "one")
        _ = self.share(str(report), "tyler")
        shared = self.shared_folder() / "report.pdf"
        stamp = shared.stat().st_mtime_ns
        time.sleep(0.01)
        status, out, _ = self.share(str(report), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(shared.stat().st_mtime_ns, stamp)
        self.assertIn("already", out)

    def test_a_file_he_deleted_comes_back_when_it_is_shared_again(self) -> None:
        report = self.source("report.pdf", "one")
        _ = self.share(str(report), "tyler")
        (self.shared_folder() / "report.pdf").unlink()
        _ = self.share(str(report), "tyler")
        self.assertEqual(self.shared_names(), ["report.pdf"])

    def test_nothing_is_left_beside_the_file_when_it_is_done(self) -> None:
        _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.assertEqual(
            sorted(path.name for path in self.shared_folder().iterdir()),
            ["report.pdf"],
        )

    def test_two_sessions_sharing_at_once_both_keep_their_file(self) -> None:
        first = self.source("report.pdf", "one", "first")
        second = self.source("report.pdf", "two", "second")
        copy = shutil.copyfile
        copying = threading.Event()
        started: list[subprocess.Popen[str]] = []

        def share_in_the_middle(source: Path, target: Path) -> None:
            _ = copy(source, target)
            if not copying.is_set():
                copying.set()
                started.append(self.share_from_another_process(second))
                turn = cast("IO[str]", started[0].stdout).readline()
                self.assertEqual(turn, "asking for its turn\n")

        with mock.patch.object(shutil, "copyfile", share_in_the_middle):
            status, _, _ = self.share(str(first), "tyler")
        out, err = started[0].communicate(timeout=60)
        self.assertEqual((status, started[0].returncode), (0, 0), err)
        self.assertIn("saved as report 2.pdf", out)
        folder = self.shared_folder()
        self.assertEqual((folder / "report.pdf").read_text(), "one")
        self.assertEqual((folder / "report 2.pdf").read_text(), "two")

    def share_from_another_process(self, path: Path) -> subprocess.Popen[str]:
        child = f"""
import sys
sys.path[:0] = {[str(REPOSITORY), str(REPOSITORY / "tests")]!r}
from pathlib import Path
import share_file as tests
script = tests.load_script()
script.ICLOUD_DRIVE = Path({str(self.script.ICLOUD_DRIVE)!r})
script.STATE = Path({str(self.script.STATE)!r})
script.this_host = lambda: tests.HERE
script.start_service = lambda: None
script.link = lambda item: item.name
tests.mac_in_use.survey = lambda: tests.mac_in_use.Survey([tests.mac(tests.PRO, 1, None)], [])
take_turn = script.fcntl.flock
def say_then_take_turn(lock, kind):
    print("asking for its turn", flush=True)
    take_turn(lock, kind)
script.fcntl.flock = say_then_take_turn
sys.argv = ["share-file", {str(path)!r}, "tyler"]
sys.exit(script.main())
"""
        return subprocess.Popen(
            [sys.executable, "-c", child],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def test_a_folder_is_shared_as_one_zip(self) -> None:
        folder = self.sources / "shots"
        folder.mkdir()
        _ = (folder / "one.png").write_bytes(b"x")
        status, _, _ = self.share(str(folder), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["shots.zip"])
        listing = subprocess.run(
            ["/usr/bin/unzip", "-l", str(self.shared_folder() / "shots.zip")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn("shots/one.png", listing.stdout)

    def test_it_is_there_when_this_mac_is_the_one_he_is_using(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 2, None), mac(AIR, 900, "air")], [])
        status, out, _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.remote_commands, [])
        self.assertIn("Tell Tyler: report.pdf is in iCloud Drive", out)

    def test_it_is_confirmed_on_the_mac_he_is_using_before_success(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None), mac(AIR, 3, "air")], [])
        report = self.source("report.pdf", "one")
        status, out, _ = self.share(str(report), "tyler")
        self.assertEqual(status, 0)
        host, command = self.remote_commands[0]
        self.assertEqual(host, "air")
        self.assertIn(self.script.CHECK_ARRIVAL, command)
        shared = (self.shared_folder() / "report.pdf").stat()
        self.assertIn("report.pdf", command)
        self.assertIn(str(shared.st_size), command)
        self.assertIn(str(int(shared.st_mtime)), command)
        self.assertIn(ONE_DIGEST, command)
        self.assertIn("Confirmed on air", out)

    def test_one_confirmation_covers_every_file_on_the_selected_mac(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None), mac(AIR, 3, "air")], [])
        first = self.source("report.pdf", "one")
        second = self.source("next report.pdf", "two")
        status, _, _ = self.share(str(first), str(second), "tyler")
        self.assertEqual(status, 0)
        [(host, command)] = self.remote_commands
        self.assertEqual(host, "air")
        self.assertEqual(command[4], "45")
        self.assertEqual(command[5::4], [first.name, second.name])
        self.assertEqual(
            command[8::4], [ONE_DIGEST, hashlib.sha256(b"two").hexdigest()]
        )

    def test_a_disconnect_during_confirmation_keeps_the_local_copy_pending(
        self,
    ) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None), mac(AIR, 3, "air")], [])
        with mock.patch.object(
            self.script, "run_remote", side_effect=hosts.HostError("lost connection")
        ):
            status, out, err = self.share(str(self.source("one.pdf", "one")), "tyler")
        self.assertEqual(status, 3)
        self.assertIn("lost connection", err)
        self.assertNotIn("Confirmed on", out)
        self.assertEqual((self.shared_folder() / "one.pdf").read_bytes(), b"one")

    def test_the_only_thing_run_on_another_mac_is_a_python_snippet(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None), mac(AIR, 3, "air")], [])
        _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.session_terminal = "block:abc@air"
        _ = self.share(str(self.source("notes.md", "two")), "builder")
        self.assertGreaterEqual(len(self.remote_commands), 2)
        for _, command in self.remote_commands:
            self.assertEqual(command[:3], ["/opt/homebrew/bin/python3", "-I", "-c"])

    def test_a_file_that_has_not_reached_that_mac_is_not_reported_as_there(
        self,
    ) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None), mac(AIR, 3, "air")], [])
        self.arrival = "missing\n"
        status, out, _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.assertEqual(status, 3)
        self.assertIn("couldn't confirm", out)
        self.assertNotIn("is in iCloud Drive", out)
        self.assertEqual(self.shared_names(), ["report.pdf"])

    def test_a_mac_that_does_not_answer_means_later_not_done(self) -> None:
        self.survey = mac_in_use.Survey([mac(PRO, 900, None)], ["air"])
        status, out, _ = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.assertEqual(status, 3)
        self.assertIn("air", out)
        self.assertIn("did not answer", out)
        self.assertIn("will arrive", out)
        self.assertNotIn("is in iCloud Drive", out)
        self.assertEqual(self.shared_names(), ["report.pdf"])

    def test_no_icloud_drive_on_this_mac_is_a_failure(self) -> None:
        self.script.ICLOUD_DRIVE = self.root / "missing"
        status, out, err = self.share(str(self.source("report.pdf", "one")), "tyler")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("iCloud Drive", err)

    def test_the_name_tyler_is_matched_without_regard_to_case(self) -> None:
        status, _, _ = self.share(str(self.source("report.pdf", "one")), "Tyler")
        self.assertEqual(status, 0)
        self.assertEqual(self.shared_names(), ["report.pdf"])


class EvictedFileTest(unittest.TestCase):
    def test_reading_a_file_icloud_evicted_downloads_it(self) -> None:
        printed = subprocess.run(
            [sys.executable, "-I", "-c", RUN_THEN_PRINT_POLICY, str(SCRIPT)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(printed, "off, then on\n")


class UsageTest(ShareFileTestCase):
    def test_one_argument_prints_the_usage_and_exits_two(self) -> None:
        status, _, err = self.share("report.pdf")
        self.assertEqual(status, 2)
        self.assertIn("Usage: share-file", err)

    def test_no_arguments_prints_the_usage_and_exits_two(self) -> None:
        status, _, err = self.share()
        self.assertEqual(status, 2)
        self.assertIn("Usage: share-file", err)


class RemoteSnippetTest(ShareFileTestCase):
    def run_snippet(self, home: Path, snippet: str, *arguments: str) -> str:
        done = subprocess.run(
            [sys.executable, "-I", "-c", snippet, *arguments],
            env={"HOME": str(home), "PATH": os.environ["PATH"]},
            timeout=60,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_preparing_the_inbox_makes_the_folder_and_prints_home(self) -> None:
        home = self.root / "remote-home"
        home.mkdir()
        shown = self.run_snippet(home, self.script.PREPARE_INBOX, "abc123", "14")
        self.assertEqual(shown.strip(), str(home.resolve()))
        self.assertTrue((home / INBOX / "abc123").is_dir())

    def test_preparing_the_inbox_removes_copies_past_the_keep_time(self) -> None:
        home = self.root / "remote-home"
        old = home / INBOX / "old1" / "report.pdf"
        old.parent.mkdir(parents=True)
        _ = old.write_text("old")
        _ = self.run_snippet(home, self.script.PREPARE_INBOX, "new1", "0")
        self.assertFalse(old.exists())
        self.assertFalse(old.parent.exists())
        self.assertTrue((home / INBOX / "new1").is_dir())

    def test_preparing_the_inbox_keeps_recent_copies(self) -> None:
        home = self.root / "remote-home"
        recent = home / INBOX / "old1" / "report.pdf"
        recent.parent.mkdir(parents=True)
        _ = recent.write_text("recent")
        _ = self.run_snippet(home, self.script.PREPARE_INBOX, "new1", "14")
        self.assertEqual(recent.read_text(), "recent")

    def shown_for(self, home: Path, size: int, mtime: int, setup: str = "") -> str:
        return self.run_snippet(
            home,
            WAIT_ENDS_AT_THE_SECOND_PAUSE + setup + self.script.CHECK_ARRIVAL,
            "1",
            "report.pdf",
            str(size),
            str(mtime),
            ONE_DIGEST,
        ).strip()

    def remote_file(self, content: str) -> tuple[Path, int]:
        home = self.root / "remote-home"
        folder = home / "Library/Mobile Documents/com~apple~CloudDocs/From agents"
        folder.mkdir(parents=True)
        report = folder / "report.pdf"
        _ = report.write_text(content)
        return home, int(report.stat().st_mtime)

    def test_arrival_is_confirmed_by_reading_the_expected_bytes(self) -> None:
        home, stamp = self.remote_file("one")
        self.assertEqual(self.shown_for(home, 3, stamp), "arrived")

    def test_a_batch_with_only_one_arrival_is_pending(self) -> None:
        home, stamp = self.remote_file("one")
        expected = ("3", str(stamp), ONE_DIGEST)
        shown = self.run_snippet(
            home,
            WAIT_ENDS_AT_THE_SECOND_PAUSE + self.script.CHECK_ARRIVAL,
            "1",
            "report.pdf",
            *expected,
            "missing.pdf",
            *expected,
        )
        self.assertEqual(shown.strip(), "missing")

    def test_same_size_and_time_with_other_bytes_is_pending(self) -> None:
        home, stamp = self.remote_file("two")
        self.assertEqual(self.shown_for(home, 3, stamp), "missing")

    def test_the_same_stale_copy_is_hashed_once_until_replaced(self) -> None:
        home, stamp = self.remote_file("two")
        setup = """
import hashlib, os, time
original = hashlib.file_digest
def counted(*args):
    print("hash")
    return original(*args)
hashlib.file_digest = counted
def replace_on_second_pause(_):
    replace_on_second_pause.count += 1
    if replace_on_second_pause.count == 2:
        old = folder / "report.pdf"
        new = folder / "updated.pdf"
        new.write_bytes(b"one")
        os.utime(new, ns=(old.stat().st_atime_ns, old.stat().st_mtime_ns))
        new.replace(old)
    assert replace_on_second_pause.count <= 2
replace_on_second_pause.count = 0
time.sleep = replace_on_second_pause
"""
        self.assertEqual(self.shown_for(home, 3, stamp, setup), "hash\nhash\narrived")

    def test_a_placeholder_gets_one_request_and_still_needs_a_read(self) -> None:
        home, stamp = self.remote_file("one")
        setup = """
import os, stat, subprocess
from pathlib import Path
original = Path.lstat
def placeholder(path):
    return os.stat_result(original(path), {"st_flags": stat.SF_DATALESS})
def request(command, **kwargs):
    assert command[:4] == ["/usr/bin/osascript", "-l", "JavaScript", "-e"]
    assert "startDownloadingUbiquitousItemAtURLError" in command[4]
    assert command[5:] == [str(folder / "report.pdf")]
    print("request")
Path.lstat = placeholder
subprocess.run = request
"""
        self.assertEqual(self.shown_for(home, 3, stamp, setup), "request\nmissing")
        self.assertEqual(self.shown_for(home, 4, stamp, setup), "missing")
        materialize = (
            setup
            + """
def download(command, **kwargs):
    request(command)
    Path.lstat = original
subprocess.run = download
"""
        )
        self.assertEqual(
            self.shown_for(home, 3, stamp, materialize), "request\narrived"
        )

    def test_a_blocked_or_unreadable_file_cannot_confirm_delivery(self) -> None:
        home, stamp = self.remote_file("one")
        for action in (
            "raise BlockingIOError(11, 'try again')",
            "start_timer(signal.ITIMER_REAL, 0.1); time.sleep = pause; pause(300)",
        ):
            with self.subTest(action):
                setup = f"""
import time
from pathlib import Path
def unavailable(*args):
    {action}
Path.open = unavailable
"""
                self.assertEqual(self.shown_for(home, 3, stamp, setup), "missing")

    def test_a_file_of_another_size_or_time_is_not_the_one(self) -> None:
        home, stamp = self.remote_file("one")
        self.assertEqual(self.shown_for(home, 4, stamp), "missing")
        self.assertEqual(self.shown_for(home, 3, stamp - 5), "missing")

    def test_a_file_that_never_appears_is_reported_missing_after_the_wait(self) -> None:
        home = self.root / "remote-home"
        home.mkdir()
        shown = self.run_snippet(
            home,
            self.script.CHECK_ARRIVAL,
            "0.2",
            "report.pdf",
            "3",
            "1",
            ONE_DIGEST,
        )
        self.assertEqual(shown.strip(), "missing")


if __name__ == "__main__":
    unittest.main()
