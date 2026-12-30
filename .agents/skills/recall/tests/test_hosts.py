"""--host: another Mac's sessions are searched in its own index, through a Rex block, and labeled with its name.

A fake rex on PATH stands in for the Rex hosts. It answers each host from a fixture, records the command each
new block would run and which blocks were closed, so the tests see what recall asked of each Mac.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import override
from unittest import mock

import recall
from support import Corpus, claude_entry, pointed_at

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

AIR = "Tylers-MacBook-Air"
HOSTS: list[dict[str, object]] = [
    {"label": "air", "endpoints": ["https://air.example", "ssh://tyler@air.local"]},
    {"label": "MacBook Air Rex", "endpoints": ["https://air.example"]},
    {"label": "studio", "endpoints": ["https://studio.example"]},
]


def answer_from(host: str, *rows: dict[str, object], exit_code: int = 0) -> str:
    return json.dumps(
        {
            "host": host,
            "verb": "Found",
            "total_sessions": 40,
            "total_messages": 900,
            "shown": list(rows),
            "nothing_found": "No matching sessions found",
            "exit_code": exit_code,
        }
    )


def remote_row(session_id: str, excerpt: str) -> dict[str, object]:
    return {
        "session_id": session_id,
        "source": "claude",
        "file_path": f"/Users/tyler/.claude/projects/-Users-tyler-Code/{session_id}.jsonl",
        "project": "/Users/tyler/Code",
        "slug": "air-session",
        "timestamp": 1796400000000,
        "excerpt": excerpt,
        "rank": -4.5,
        "transcript_gone": False,
    }


class Hosts(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    tmp: Path
    corpus: Corpus
    db: str
    config: Path
    answers: dict[str, dict[str, object]]
    local_hosts: list[dict[str, object]]
    unreachable: list[str]

    @override
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.corpus = Corpus(self.tmp / "corpus")
        self.db = str(self.tmp / "index.db")
        rex_bin = self.tmp / "bin"
        rex_bin.mkdir()
        (rex_bin / "rex").write_text(FAKE_REX)
        (rex_bin / "rex").chmod(0o755)
        self.config = self.tmp / "rex" / "config.json"
        self.config.parent.mkdir()
        self.answers = {}
        self.local_hosts = []
        self.unreachable = []
        environ = {
            "PATH": f"{rex_bin}:{os.environ['PATH']}",
            "FAKE_REX": str(self.config),
        }
        self.enterContext(mock.patch.dict(os.environ, environ))
        # The suite runs on the Air too, where the Mac answering as AIR would be this one.
        self.enterContext(
            mock.patch.object(recall, "this_mac", return_value="This-Mac")
        )
        self.corpus.claude_session(
            "11111111-1111-1111-1111-111111111111",
            [claude_entry("a distinctive turn here")],
        )

    def answer(self, host: str, *lines: str, exit_code: int = 0) -> None:
        self.answers[host] = {"lines": list(lines), "exit": exit_code}

    def run_main(self, *argv: str) -> tuple[str, str, int | str | None]:
        self.config.write_text(
            json.dumps(
                {
                    "hosts": HOSTS,
                    "local_hosts": self.local_hosts,
                    "answers": self.answers,
                    "unreachable": self.unreachable,
                }
            )
        )
        saved = sys.argv
        sys.argv = ["recall.py", *argv]
        out = io.StringIO()
        err = io.StringIO()
        try:
            with (
                pointed_at(self.corpus, self.db),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                try:
                    recall.main()
                except SystemExit as e:
                    return out.getvalue(), err.getvalue(), e.code
                return out.getvalue(), err.getvalue(), 0
        finally:
            sys.argv = saved

    def command_sent_to(self, host: str) -> list[str] | None:
        sent = self.config.parent / f"{host}.command"
        return json.loads(sent.read_text()) if sent.exists() else None

    def test_another_macs_results_come_back_labeled_with_its_name(self) -> None:
        self.answer(
            "air",
            "Indexed 3 sessions in 0.1s",
            answer_from(AIR, remote_row("aaaa", "the distinctive word on the Air")),
        )
        out, err, code = self.run_main("distinctive", "--host", "air")
        self.assertEqual(code, 0)
        self.assertIn(f"Found 1 sessions on {recall.this_mac()} (index:", out)
        self.assertIn(
            f"Found 1 sessions on {AIR} (index: 40 sessions, 900 messages):", out
        )
        self.assertIn(f"[claude on {AIR}]", out)
        self.assertIn("> the distinctive word on the Air", out)
        self.assertIn("air: Indexed 3 sessions in 0.1s", err)
        self.assertEqual(
            self.command_sent_to("air"),
            [
                ".claude/skills/recall/scripts/recall.py",
                "distinctive",
                "--limit",
                "10",
                "--json",
            ],
        )
        self.assertEqual((self.config.parent / "closed").read_text(), "air\n")

    def test_filters_travel_to_the_other_mac(self) -> None:
        self.answer("air", answer_from(AIR))
        self.run_main(
            "distinctive",
            "--host",
            "air",
            "--project",
            "/Users/tyler/Code",
            "--days",
            "3",
            "--source",
            "codex",
            "--limit",
            "4",
        )
        self.assertEqual(
            self.command_sent_to("air"),
            [
                ".claude/skills/recall/scripts/recall.py",
                "distinctive",
                "--project",
                "/Users/tyler/Code",
                "--days",
                "3",
                "--source",
                "codex",
                "--limit",
                "4",
                "--json",
            ],
        )

    def test_the_tool_call_filter_travels_to_the_other_mac(self) -> None:
        for flag in ("--no-tools", "--tools-only"):
            with self.subTest(flag=flag):
                self.answer("air", answer_from(AIR))
                self.run_main("distinctive", "--host", "air", flag)
                self.assertEqual(
                    self.command_sent_to("air"),
                    [
                        ".claude/skills/recall/scripts/recall.py",
                        "distinctive",
                        "--limit",
                        "10",
                        flag,
                        "--json",
                    ],
                )

    def test_windows_uses_the_python_launcher_without_shell_expansion(self) -> None:
        project = r"C:\Users\Tyler\Code\A & B"
        query = '"price $5 & (beta); 100% | café"'
        row = remote_row("aaaa", "café") | {"project": project, "source": "codex"}
        self.answer("gaming", answer_from("Desktop", row))
        out, err, code = self.run_main(query, "--host", "gaming", "--project", project)
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.command_sent_to("gaming"),
            [
                "pymanager.exe",
                "exec",
                "-V:>=3.14",
                "-X",
                "utf8",
                ".agents/skills/recall/scripts/recall.py",
                query,
                "--project",
                project,
                "--limit",
                "10",
                "--json",
            ],
        )
        self.assertEqual((self.config.parent / "gaming.shell").read_text(), "none")
        self.assertEqual(
            (self.config.parent / "gaming.env").read_text(),
            json.dumps({"PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"}),
        )
        self.assertIn("A & B [codex on Desktop]", out)
        self.assertIn(project, out)
        self.assertIn("café", out)
        self.assertEqual((self.config.parent / "closed").read_text(), "gaming\n")

    def test_all_searches_each_mac_once(self) -> None:
        self.answer("air", answer_from(AIR))
        self.answer("studio", answer_from("Studio"))
        self.run_main("distinctive", "--host", "all")
        self.assertIsNotNone(self.command_sent_to("air"))
        self.assertIsNotNone(self.command_sent_to("studio"))
        self.assertIsNone(self.command_sent_to("MacBook Air Rex"))
        self.assertFalse((self.config.parent / "local-hosts-read").exists())

    def test_a_mac_that_cannot_be_reached_makes_the_answer_partial(self) -> None:
        self.unreachable.append("studio")
        out, err, code = self.run_main("distinctive", "--host", "studio")
        self.assertEqual(code, recall.EXIT_DEGRADED_INDEX)
        self.assertIn(
            "recall: could not search studio: rex session ls on studio failed: Error: cannot reach studio",
            err,
        )
        self.assertIn(f"Found 1 sessions on {recall.this_mac()}", out)

    def test_an_answer_that_is_not_recalls_makes_the_answer_partial(self) -> None:
        self.answer(
            "air",
            "zsh: no such file or directory: .claude/skills/recall/scripts/recall.py",
            exit_code=127,
        )
        _, err, code = self.run_main("distinctive", "--host", "air")
        self.assertEqual(code, recall.EXIT_DEGRADED_INDEX)
        self.assertIn(
            "recall: could not search air: recall's answer from air is not JSON", err
        )

    def test_an_index_the_other_mac_cannot_read_leaves_the_answer_unknown(self) -> None:
        self.answer(
            "air",
            "Cannot use the index at /Users/tyler/.recall.db: disk I/O error",
            exit_code=recall.EXIT_BROKEN_INDEX,
        )
        _, err, code = self.run_main("distinctive", "--host", "air")
        self.assertEqual(code, recall.EXIT_BROKEN_INDEX)
        self.assertIn("air: Cannot use the index", err)

    def test_nothing_found_anywhere_exits_one_and_says_where(self) -> None:
        self.answer("air", answer_from(AIR, exit_code=recall.EXIT_NO_RESULTS))
        out, _, code = self.run_main("nothingmatchesxyz", "--host", "air")
        self.assertEqual(code, recall.EXIT_NO_RESULTS)
        self.assertIn(f"No matching sessions found on {recall.this_mac()}.", out)
        self.assertIn(f"No matching sessions found on {AIR}.", out)

    def test_this_mac_reached_again_through_a_host_is_shown_once(self) -> None:
        self.answer(
            "air",
            answer_from(recall.this_mac(), remote_row("aaaa", "the distinctive word")),
        )
        out, _, _ = self.run_main("distinctive", "--host", "air")
        self.assertEqual(out.count("Found 1 sessions on"), 1)

    def test_whether_a_transcript_is_gone_is_the_other_macs_answer(self) -> None:
        gone = remote_row("bbbb", "the distinctive word") | {"transcript_gone": True}
        self.answer(
            "air", answer_from(AIR, remote_row("aaaa", "the distinctive word"), gone)
        )
        out, _, _ = self.run_main("distinctive", "--host", "air")
        self.assertIn("/aaaa.jsonl\n", out)
        self.assertIn("/bbbb.jsonl  (transcript gone)\n", out)

    def test_json_is_the_form_host_reads_back(self) -> None:
        out, _, code = self.run_main("distinctive", "--json")
        self.assertEqual(code, 0)
        listing = recall.listing_from_json(out.strip(), "here")
        self.assertEqual(listing.host, recall.this_mac())
        self.assertEqual(
            [shown.result.session_id for shown in listing.shown],
            ["11111111-1111-1111-1111-111111111111"],
        )

    def test_json_reports_this_mac_only(self) -> None:
        _, err, code = self.run_main("distinctive", "--json", "--host", "air")
        self.assertEqual(code, 2)
        self.assertIn("--json reports this Mac only", err)


class AlwaysOn(Hosts):
    def set_roles(self, this: str, role: str) -> None:
        (self.corpus.root / "machines.conf").write_text(
            f"# HostName role\n{this}   {role}\nTylers-Studio   {'agent' if role != 'agent' else 'personal'}\n"
        )

    def test_a_mac_that_is_not_always_on_searches_the_always_on_mac_live_in_a_plain_search(
        self,
    ) -> None:
        self.set_roles("This-Mac", "personal")
        self.answer(
            "studio",
            answer_from(
                "Tylers-Studio", remote_row("ssss", "words only the studio knows")
            ),
        )
        out, _, code = self.run_main("studio")
        self.assertEqual(code, 0)
        self.assertIn("ssss", out)
        self.assertIn("[claude on Tylers-Studio]", out)
        self.assertIsNotNone(self.command_sent_to("studio"))

    def test_a_confirmed_local_route_skips_merged_discovery(self) -> None:
        self.set_roles("This-Mac", "personal")
        self.local_hosts = [
            HOSTS[-1],
            {"label": "Studio Rex", "endpoints": ["https://studio.example"]},
        ]
        self.answer(
            "studio",
            answer_from(
                "Tylers-Studio", remote_row("ssss", "words only the studio knows")
            ),
        )
        with mock.patch.dict(os.environ, {"REX_SERVER": "unrelated.example"}):
            out, _, code = self.run_main("studio")
        self.assertEqual(code, 0)
        self.assertIn("ssss", out)
        self.assertTrue((self.config.parent / "local-hosts-read").exists())
        self.assertFalse((self.config.parent / "merged-hosts-read").exists())
        self.assertEqual((self.config.parent / "closed").read_text(), "studio\n")

    def test_an_explicit_host_takes_precedence_over_the_configured_agent(self) -> None:
        self.set_roles("This-Mac", "personal")
        self.local_hosts = [HOSTS[-1]]
        self.answer("air", answer_from(AIR, remote_row("aaaa", "distinctive")))
        out, _, code = self.run_main("distinctive", "--host", "air")
        self.assertEqual(code, 0)
        self.assertIn("aaaa", out)
        self.assertIsNone(self.command_sent_to("studio"))
        self.assertFalse((self.config.parent / "local-hosts-read").exists())

    def test_an_unconfirmed_local_route_defers_to_merged_discovery(self) -> None:
        self.set_roles("This-Mac", "personal")
        self.local_hosts = [
            {"label": "Old studio", "endpoints": ["https://old-studio.example"]}
        ]
        self.answer(
            "studio", answer_from("Tylers-Studio", remote_row("ssss", "studio"))
        )
        cases = (
            answer_from("Another-Mac", remote_row("wrong", "studio")),
            answer_from("Tylers-Studio", remote_row("wrong", "studio"), exit_code=4),
        )
        for answer in cases:
            with self.subTest(answer=answer):
                self.answer("Old studio", "probe diagnostic", answer)
                out, err, code = self.run_main("studio")
                self.assertEqual(code, 0)
                self.assertIn("ssss", out)
                self.assertNotIn("wrong", out)
                self.assertNotIn("probe diagnostic", err)
        self.assertEqual(
            (self.config.parent / "closed").read_text(),
            "Old studio\nstudio\nOld studio\nstudio\n",
        )

    def test_an_always_on_mac_unreachable_is_said_plainly_and_the_local_results_still_show(
        self,
    ) -> None:
        self.set_roles("This-Mac", "personal")
        self.unreachable.append("studio")
        out, err, code = self.run_main("distinctive")
        self.assertEqual(code, 4)
        self.assertIn(
            "studio, the always-on Mac, could not be searched, so its sessions are missing",
            err,
        )
        self.assertIn("11111111", out)

    def test_the_always_on_mac_searches_only_itself_in_a_plain_search(self) -> None:
        self.set_roles("This-Mac", "agent")
        out, _, code = self.run_main("distinctive")
        self.assertEqual(code, 0)
        self.assertIsNone(self.command_sent_to("studio"))
        self.assertNotIn(" on studio", out)

    def test_only_the_always_on_role_mirrors_other_macs(self) -> None:
        repository = Path(__file__).resolve().parents[4]
        agent_jobs = {
            path.name
            for path in (repository / "LaunchAgents" / "agent").glob("*.plist")
        }
        shared_jobs = {
            path.name for path in (repository / "LaunchAgents").glob("*.plist")
        }
        self.assertIn("com.tylerlaprade.recall-mirror.plist", agent_jobs)
        self.assertNotIn("com.tylerlaprade.recall-mirror.plist", shared_jobs)


if __name__ == "__main__":
    unittest.main()
