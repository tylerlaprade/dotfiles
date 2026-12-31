from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import cast, override

REPOSITORY = Path(__file__).resolve().parents[1]
WRAPPER = REPOSITORY / "scripts/bin/recall-over-rex"
SETTINGS = REPOSITORY / ".config/recall/config.toml"
MIRROR_JOB = "com.tylerlaprade.recall-mirror.plist"

FAKE_REX = """#!/opt/homebrew/bin/python3
import json, os, sys
from pathlib import Path

config = json.loads(Path(os.environ["FAKE_REX"]).read_text())
state = Path(os.environ["FAKE_REX"]).parent
words = sys.argv[1:]
host = None
if words[:1] == ["-S"]:
    host, words = words[1], words[2:]
answer = config["answers"].get(host, {"lines": [], "exit": 0})
if words[:2] == ["hosts", "list"]:
    (state / "merged-hosts-read").touch()
    print(json.dumps({"hosts": [{"host": entry} for entry in config["hosts"]]}))
elif words == ["api", "call", "hosts.list"]:
    if "REX_SERVER" in os.environ:
        sys.exit("hosts.list used the inherited server")
    (state / "local-hosts-read").touch()
    print(json.dumps({"hosts": config["local_hosts"]}))
elif words[:2] == ["session", "ls"]:
    if host in config["unreachable"]:
        sys.exit(f"Error: cannot reach {host}")
    print(json.dumps({"sessions": [{"session_id": "session:1", "label": "Bosses"}]}))
elif words == ["server", "status", "--json"]:
    transport = "named_pipe" if host == "gaming" else "unix"
    print(json.dumps({"listeners": [{"transport": transport}]}))
elif words[:2] == ["api", "call"] and "session.new_block" in words:
    block = json.loads(words[-1])
    (state / f"{host}.shell").write_text(block["options"].get("shell", ""))
    (state / f"{host}.env").write_text(json.dumps(block["options"].get("env", {})))
    (state / f"{host}.command").write_text(json.dumps(block["options"]["command"]))
    print(json.dumps({"block_id": "block:1"}))
elif words[:1] == ["wait"]:
    print(json.dumps({"exit_code": answer["exit"]}))
    sys.exit(answer["exit"])
elif words[:1] == ["capture"]:
    print("\\n".join(answer["lines"]))
elif words[:2] == ["api", "call"] and "block.close" in words:
    with (state / "closed").open("a") as closed:
        closed.write(f"{host}\\n")
else:
    sys.exit(f"fake rex: unexpected {words}")
"""

HOSTS: list[dict[str, object]] = [
    {"label": "air", "endpoints": ["https://air.example", "ssh://sam@air.local"]},
    {"label": "MacBook Studio", "endpoints": ["https://studio.example"]},
    {"label": "gaming", "endpoints": ["https://gaming.example"]},
]
COMMAND = 'env PATH="$HOME/.local/bin:$PATH" recall --limit 10 --json -- '


class RecallOverRex(unittest.TestCase):
    tmp: Path
    answers: dict[str, dict[str, object]]
    local_hosts: list[dict[str, object]]
    unreachable: list[str]

    @override
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rex = self.tmp / "bin/rex"
        rex.parent.mkdir()
        _ = rex.write_text(
            FAKE_REX.replace("/opt/homebrew/bin/python3", sys.executable)
        )
        rex.chmod(0o755)
        self.answers = {}
        self.local_hosts = HOSTS
        self.unreachable = []

    def run_wrapper(self, host: str, command: str) -> subprocess.CompletedProcess[str]:
        config = self.tmp / "config.json"
        _ = config.write_text(
            json.dumps(
                {
                    "hosts": HOSTS,
                    "local_hosts": self.local_hosts,
                    "answers": self.answers,
                    "unreachable": self.unreachable,
                }
            )
        )
        return subprocess.run(
            [sys.executable, WRAPPER, host, command],
            env={
                **os.environ,
                "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                "FAKE_REX": str(config),
                "REX_SERVER": "unrelated.example",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def sent_to(self, host: str) -> list[str]:
        return cast("list[str]", json.loads((self.tmp / f"{host}.command").read_text()))

    def test_the_command_runs_on_the_host_and_its_answer_and_status_come_back(
        self,
    ) -> None:
        self.answers["air"] = {"lines": ["Indexed 3 sessions", "{}"], "exit": 1}
        ran = self.run_wrapper("air", COMMAND + "wifi")
        self.assertEqual(ran.returncode, 1, ran.stderr)
        self.assertEqual(ran.stdout.split("\n")[:2], ["Indexed 3 sessions", "{}"])
        self.assertEqual(self.sent_to("air"), ["sh", "-c", COMMAND + "wifi"])
        self.assertEqual((self.tmp / "closed").read_text(), "air\n")

    def test_the_local_list_answers_before_the_merged_one_is_read(self) -> None:
        _ = self.run_wrapper("studio", COMMAND)
        self.assertEqual(self.sent_to("MacBook Studio")[:2], ["sh", "-c"])
        self.assertFalse((self.tmp / "merged-hosts-read").exists())

    def test_a_host_only_the_merged_list_holds_is_found(self) -> None:
        self.local_hosts = []
        _ = self.run_wrapper("studio", COMMAND)
        self.assertTrue((self.tmp / "merged-hosts-read").exists())
        self.assertEqual(self.sent_to("MacBook Studio")[:2], ["sh", "-c"])

    def test_windows_uses_the_python_launcher_without_shell_expansion(self) -> None:
        ran = self.run_wrapper("gaming", COMMAND + "'price $5 & (beta); 100% | café'")
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(
            self.sent_to("gaming"),
            [
                "pymanager.exe",
                "exec",
                "-V:>=3.14",
                "-X",
                "utf8",
                ".agents/skills/recall/scripts/recall.py",
                "--limit",
                "10",
                "--json",
                "--",
                "price $5 & (beta); 100% | café",
            ],
        )
        self.assertEqual((self.tmp / "gaming.shell").read_text(), "none")
        self.assertEqual(
            (self.tmp / "gaming.env").read_text(),
            json.dumps({"PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"}),
        )

    def test_a_host_that_cannot_be_reached_or_found_fails_and_says_so(self) -> None:
        self.unreachable.append("air")
        for host, said in (("air", "cannot reach air"), ("attic", "called attic")):
            with self.subTest(host=host):
                ran = self.run_wrapper(host, COMMAND)
                self.assertNotEqual(ran.returncode, 0)
                self.assertIn(said, ran.stderr)


def settings() -> dict[str, object]:
    return cast("dict[str, object]", tomllib.loads(SETTINGS.read_text()))


class Settings(unittest.TestCase):
    def test_recall_reaches_other_macs_with_only_the_system_path(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = (
            home / ".local/share/dotfiles/current" / WRAPPER.relative_to(REPOSITORY)
        )
        script.parent.mkdir(parents=True)
        _ = script.write_text("#!/bin/sh\nprintf '%s|' \"$@\"\n")
        script.chmod(0o755)
        ran = subprocess.run(
            cast("list[str]", settings()["remote_shell"]),
            env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((ran.stdout, ran.stderr), ("{host}|{command}|", ""))

    def test_the_mac_in_the_agent_role_is_the_one_always_searched(self) -> None:
        listed = cast("dict[str, dict[str, object]]", settings()["hosts"])
        always = {
            host["hostname"] for host in listed.values() if host.get("always") is True
        }
        machines = (REPOSITORY / "scripts/setup/machines.conf").read_text()
        rows = [
            line.split()
            for line in machines.splitlines()
            if line != "" and not line.startswith("#")
        ]
        self.assertEqual(always, {row[0] for row in rows if row[1] == "agent"})

    def test_only_the_agent_role_mirrors_other_macs(self) -> None:
        jobs = REPOSITORY / "LaunchAgents"
        self.assertTrue((jobs / "agent" / MIRROR_JOB).is_file())
        self.assertFalse((jobs / MIRROR_JOB).exists())


if __name__ == "__main__":
    unittest.main()
