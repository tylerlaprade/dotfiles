import os
import pty
import select
import signal
import subprocess
import tempfile
import time
import unittest
from contextlib import closing, suppress
from pathlib import Path
from typing import TYPE_CHECKING, override

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
SHELL_PART = REPOSITORY / "scripts/spawned-tab.zsh"
STARTUP = REPOSITORY / ".zshrc"
SESSION = "00000000-0000-0000-0000-000000000001"
BLOCK = "00000000-0000-0000-0000-000000000002"
LINE = f"claude --session-id {SESSION} --name Sample\\ worker"
PROMPT = b"ready> "
STEP_LIMIT_SECONDS = 30
CHECKER = """#!/bin/sh
echo $$ >> "$HOME/checker-pids"
echo "$@" >> "$HOME/asked"
read -r answer < "$HOME/answer"
echo "$answer"
"""
CLAUDE = """#!/bin/sh
echo "claude $*" >> "$HOME/ran"
env | grep '^SPAWNED_' >> "$HOME/leaked"
exit "$(cat "$HOME/status")"
"""


class Shell:
    def __init__(
        self, home: Path, *, tagged: bool = True, under_login: bool = False
    ) -> None:
        self.screen: bytearray = bytearray()
        self.seen: int = 0
        self.status: int | None = None
        environ = {
            "HOME": str(home),
            "ZDOTDIR": str(home),
            "PATH": f"{home}/bin:{os.environ['PATH']}",
            "TERM": "xterm-256color",
            "REX_BLOCK": f"block:{BLOCK}",
        }
        if tagged:
            environ |= {"SPAWNED_SESSION": SESSION, "SPAWNED_LINE": LINE}
        self.pid: int
        self.terminal: int
        self.pid, self.terminal = pty.fork()
        if self.pid == 0:
            if under_login:
                os.execve("/bin/sh", ["login", "-c", "/bin/zsh -l; exit"], environ)
            os.execve("/bin/zsh", ["-zsh"], environ)

    def read(self) -> None:
        if select.select([self.terminal], [], [], 0.02)[0] == []:
            return
        try:
            self.screen.extend(os.read(self.terminal, 4096))
        except OSError:
            return

    def until(self, done: Callable[[], bool], step: str) -> None:
        deadline = time.monotonic() + STEP_LIMIT_SECONDS
        while not done():
            if time.monotonic() > deadline:
                raise TimeoutError(f"{step}; the screen shows {bytes(self.screen)!r}")
            self.read()

    def prompt(self) -> None:
        self.until(
            lambda: self.screen.find(PROMPT, self.seen) >= 0, "the shell shows a prompt"
        )
        self.seen = len(self.screen)

    def type(self, text: str) -> None:
        _ = os.write(self.terminal, text.encode())

    def ended(self) -> bool:
        if self.status is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid != 0:
                self.status = os.waitstatus_to_exitcode(status)
        return self.status is not None

    def kill(self) -> None:
        if not self.ended():
            with suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGKILL)
            self.until(self.ended, "the shell ended")

    def close(self) -> None:
        self.kill()
        os.close(self.terminal)


class SpawnedTabTest(unittest.TestCase):
    home: Path
    record: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.addCleanup(self.stop_checkers)
        self.record = self.home / ".local/state/agents/spawned-tabs" / BLOCK
        snapshot = self.home / ".local/share/dotfiles/current"
        snapshot.parent.mkdir(parents=True)
        snapshot.symlink_to(REPOSITORY)
        checker = (
            self.home / ".local/share/agents/current/bossman/bin" / "tab-may-close"
        )
        checker.parent.mkdir(parents=True)
        (self.home / "bin").mkdir()
        for path, script in (
            (checker, CHECKER),
            (self.home / "bin/claude", CLAUDE),
            (self.home / "bin/codex", CLAUDE),
        ):
            _ = path.write_text(script)
            path.chmod(0o755)
        os.mkfifo(self.home / "answer")
        self.claude_exits(0)
        wiring = [
            line for line in STARTUP.read_text().splitlines() if SHELL_PART.name in line
        ]
        self.assertEqual(len(wiring), 1)
        _ = (self.home / ".zshrc").write_text(
            f"PROMPT='{PROMPT.decode()}'\nunsetopt prompt_sp\n{wiring[0]}\n"
        )

    def stop_checkers(self) -> None:
        pids = self.home / "checker-pids"
        if not pids.exists():
            return
        for line in pids.read_text().splitlines():
            if line.isdigit():
                with suppress(ProcessLookupError):
                    os.kill(int(line), signal.SIGKILL)

    def claude_exits(self, status: int) -> None:
        _ = (self.home / "status").write_text(str(status))

    def lines(self, name: str) -> list[str]:
        path = self.home / name
        return path.read_text().splitlines() if path.exists() else []

    def shell(self, *, tagged: bool = True) -> Shell:
        shell = Shell(self.home, tagged=tagged)
        self.addCleanup(shell.close)
        shell.prompt()
        return shell

    def asked(self, shell: Shell, times: int = 1) -> list[str]:
        shell.until(lambda: len(self.lines("asked")) == times, "the shell asks")
        return self.lines("asked")[-1].split()

    def answer(self, text: str) -> None:
        with (self.home / "answer").open("w") as answer:
            _ = answer.write(f"{text}\n")

    def run_session(self) -> Shell:
        shell = self.shell()
        shell.type(f"{LINE}\n")
        shell.prompt()
        return shell

    def stays(self, shell: Shell) -> None:
        answered = shell.screen.count(b"still 42")
        shell.type("echo still $((40 + 2))\n")
        shell.until(
            lambda: shell.screen.count(b"still 42") > answered,
            "the shell still answers",
        )

    def runs_nothing(self, shell: Shell) -> bool:
        found = subprocess.run(
            ["/usr/bin/pgrep", "-P", str(shell.pid)],
            stdout=subprocess.DEVNULL,
            check=False,
        )
        return found.returncode == 1

    def never_asked(self, shell: Shell) -> None:
        shell.until(
            lambda: self.lines("asked") != [] or self.runs_nothing(shell),
            "the shell runs nothing or has asked",
        )
        self.assertEqual(self.lines("asked"), [])

    def test_the_tab_closes_when_its_session_may_go(self) -> None:
        before = int(time.time())
        shell = self.run_session()
        block, session, started = self.asked(shell)
        self.assertEqual((block, session), (f"block:{BLOCK}", SESSION))
        self.assertTrue(before <= int(started) <= time.time())
        self.assertEqual(self.record.read_text(), f"ran {started}\n")
        self.answer("close")
        shell.until(shell.ended, "the shell exits")
        self.assertEqual(shell.status, 0)
        self.assertFalse(self.record.exists())

    def test_the_tab_stays_with_the_reason_on_record(self) -> None:
        shell = self.run_session()
        started = self.asked(shell)[2]
        self.answer("a session still waits on Tyler")
        shell.until(
            lambda: (
                self.record.read_text()
                == f"ran {started}\nstays open: a session still waits on Tyler\n"
            ),
            "the reason is on record",
        )
        self.stays(shell)

    def test_a_failed_session_keeps_its_tab(self) -> None:
        self.claude_exits(3)
        shell = self.run_session()
        self.assertEqual(self.record.read_text(), "failed 3\n")
        self.stays(shell)
        self.never_asked(shell)

    def test_the_line_run_again_counts_as_use(self) -> None:
        self.claude_exits(3)
        shell = self.run_session()
        self.claude_exits(0)
        shell.type(f"{LINE}\n")
        shell.prompt()
        self.never_asked(shell)
        self.assertEqual(self.record.read_text(), "used\n")

    def test_a_line_typed_before_the_answer_keeps_the_tab(self) -> None:
        shell = self.run_session()
        _ = self.asked(shell)
        self.stays(shell)
        shell.prompt()
        self.answer("close")
        shell.until(lambda: self.runs_nothing(shell), "the check ended")
        self.stays(shell)
        self.assertEqual(self.record.read_text(), "used\n")

    def test_half_typed_text_keeps_the_tab(self) -> None:
        shell = self.run_session()
        _ = self.asked(shell)
        shell.type("echo half")
        shell.until(lambda: b"half" in shell.screen, "the text shows")
        self.answer("close")
        shell.until(lambda: self.record.read_text() == "used\n", "the use is on record")
        shell.type("way\n")
        shell.until(lambda: b"\nhalfway" in shell.screen, "the shell still answers")

    def test_a_resume_typed_as_the_answer_arrives_still_owns_the_tab(self) -> None:
        self.record.parent.mkdir(parents=True)
        _ = self.record.write_text("ran 1797000000\n")
        shell = self.shell()
        _ = self.asked(shell)
        shell.type(f"cd '{self.home}' && claude --resume ")
        shell.until(lambda: b"--resume" in shell.screen, "the text shows")
        self.answer("session-guard brings the session back")
        shell.until(
            lambda: "stays open" in self.record.read_text(), "the reason is on record"
        )
        shell.type(f"'{SESSION}'\n")
        shell.prompt()
        _ = self.asked(shell, 2)

    def test_a_shell_someone_used_never_asks_again(self) -> None:
        shell = self.shell()
        self.stays(shell)
        shell.prompt()
        shell.type(f"{LINE}\n")
        shell.prompt()
        self.stays(shell)
        shell.kill()
        restarted = self.shell()
        restarted.type(f"cd '{self.home}' && claude --resume '{SESSION}'\n")
        restarted.prompt()
        self.never_asked(restarted)
        self.assertEqual(self.record.read_text(), "used\n")

    def test_a_run_the_terminal_s_end_cuts_off_is_no_failure(self) -> None:
        _ = (self.home / "bin/claude").write_text("#!/bin/sh\nexec sleep 600\n")
        with (self.home / ".zshrc").open("a") as startup:
            _ = startup.write("print $$ >| ~/shell\n")
        shell = Shell(self.home, under_login=True)
        self.addCleanup(shell.kill)
        shell.prompt()
        shell.type(f"{LINE}\n")
        shell.until(self.record.exists, "the run is on record")
        ran = self.record.read_text()
        self.assertRegex(ran, r"^ran \d+\n$")
        with closing(select.kqueue()) as ended:
            _ = ended.control(
                [
                    select.kevent(
                        int((self.home / "shell").read_text()),
                        filter=select.KQ_FILTER_PROC,
                        flags=select.KQ_EV_ADD,
                        fflags=select.KQ_NOTE_EXIT,
                    )
                ],
                0,
            )
            os.close(shell.terminal)
            self.assertEqual(len(ended.control(None, 1, STEP_LIMIT_SECONDS)), 1)
        self.assertEqual(self.record.read_text(), ran)

    def test_a_restart_asks_about_the_run_it_cut_off(self) -> None:
        self.record.parent.mkdir(parents=True)
        _ = self.record.write_text("ran 1797000000\nstays open: a reason\n")
        shell = self.shell()
        self.assertEqual(
            self.asked(shell), [f"block:{BLOCK}", SESSION, "1797000000", "--restarted"]
        )
        self.answer("close")
        shell.until(shell.ended, "the shell exits")
        self.assertEqual(shell.status, 0)

    def test_a_restart_never_asks_about_a_failed_run(self) -> None:
        self.record.parent.mkdir(parents=True)
        _ = self.record.write_text("failed 3\n")
        self.never_asked(self.shell())

    def test_a_session_session_guard_resumes_still_owns_the_tab(self) -> None:
        for resumed in (
            f"cd '{self.home}' && claude --resume '{SESSION}'",
            f"cd '{self.home}' && CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1 claude --resume '{SESSION}' 'Go on'",
            f"cd '{self.home}' && codex resume '{SESSION}'",
        ):
            with self.subTest(resumed=resumed):
                self.record.parent.mkdir(parents=True, exist_ok=True)
                _ = self.record.write_text("ran 1797000000\n")
                (self.home / "asked").unlink(missing_ok=True)
                shell = self.shell()
                _ = self.asked(shell)
                shell.type(f"{resumed}\n")
                shell.prompt()
                started = self.asked(shell, 2)[2]
                self.assertNotEqual(started, "1797000000")
                shell.kill()

    def test_another_resume_counts_as_use(self) -> None:
        self.record.parent.mkdir(parents=True)
        _ = self.record.write_text("failed 3\n")
        shell = self.shell()
        shell.type(f"claude --resume {SESSION}\n")
        shell.prompt()
        self.assertEqual(self.record.read_text(), "used\n")

    def test_the_tag_reaches_no_program(self) -> None:
        _ = self.run_session()
        self.assertEqual(len(self.lines("ran")), 1)
        self.assertEqual(self.lines("leaked"), [])

    def test_a_shell_nobody_spawned_is_left_alone(self) -> None:
        shell = self.shell(tagged=False)
        shell.type('print -r -- "[${(k)functions[(I)_spawned*]}$SPAWNED_SESSION]"\n')
        shell.until(lambda: b"\n[]" in shell.screen, "no function is defined")
        shell.prompt()
        shell.type(f"{LINE}\n")
        shell.prompt()
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    _ = unittest.main()
