"""Tests for tool-call rows.

Each tool call is a row of its own, tagged with the "tool" role, holding the
tool's name and a short form of its input, so a search can answer "which
session ran this command" or "who did I message". Tool results stay out:
they are huge, and a search for a word would land in whatever file a session
happened to read. A denial or an error is the one exception, kept as a line.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING, override

import read_session
import recall
from recall import TOOL_ROLE, Message, Result, Scope, ToolRows
from support import (
    Corpus,
    antigravity_entry,
    antigravity_tool_call,
    assert_matches_full_rebuild,
    claude_entry,
    claude_tool_result,
    claude_tool_use,
    codex_entry,
    codex_item,
    codex_meta,
    codex_response,
    connect,
    contents,
    grok_entry,
    grok_tool_call,
    index,
    pointed_at,
)

if TYPE_CHECKING:
    from recall import JSONObject

CLAUDE_ID = "11111111-1111-1111-1111-111111111111"
CODEX_UUID = "019dff1d-385c-7822-8302-008a34dca659"
GROK_UUID = "019f7075-b809-7640-8c04-0575872411ca"


def tool(text: str) -> Message:
    return TOOL_ROLE, text


class ToolCallCase(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    tmp: Path
    corpus: Corpus
    db: str

    @override
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.corpus = Corpus(self.tmp / "corpus")
        self.db = str(self.tmp / "index.db")

    def rows(self, session_id: str) -> Counter[Message]:
        index(self.corpus, self.db)
        _, messages = contents(self.db)
        return messages.get(session_id, Counter())

    def tool_rows(self, session_id: str) -> list[str]:
        return sorted(text for role, text in self.rows(session_id) if role == TOOL_ROLE)


class ClaudeToolCalls(ToolCallCase):
    def claude(self, *entries: JSONObject) -> list[str]:
        self.corpus.claude_session(CLAUDE_ID, list(entries))
        return self.tool_rows(CLAUDE_ID)

    def test_bash_keeps_its_command(self) -> None:
        rows = self.claude(
            claude_tool_use(
                "Bash",
                {"command": "rex session new Workers", "description": "Open a tab"},
            )
        )
        self.assertEqual(rows, ["Bash: rex session new Workers"])

    def test_file_tools_keep_only_the_path(self) -> None:
        rows = self.claude(
            claude_tool_use(
                "Edit",
                {
                    "file_path": "/w/a.py",
                    "old_string": "old body",
                    "new_string": "new body",
                },
            ),
            claude_tool_use(
                "Write",
                {"file_path": "/w/b.py", "content": "whole file body"},
                tool_id="toolu_2",
            ),
            claude_tool_use(
                "Read", {"file_path": "/w/c.py", "limit": 40}, tool_id="toolu_3"
            ),
        )
        self.assertEqual(rows, ["Edit: /w/a.py", "Read: /w/c.py", "Write: /w/b.py"])

    def test_send_message_keeps_who_it_went_to_and_what_it_said(self) -> None:
        rows = self.claude(
            claude_tool_use(
                "SendMessage",
                {
                    "to": "Queen",
                    "summary": "Trailer is out",
                    "message": "The Conway trailer is live.",
                },
            )
        )
        self.assertEqual(
            rows, ["SendMessage: Queen\nTrailer is out\nThe Conway trailer is live."]
        )

    def test_an_agent_keeps_its_type_description_and_the_start_of_its_prompt(
        self,
    ) -> None:
        prompt = "You are a reviewer. " + "x" * 2000
        rows = self.claude(
            claude_tool_use(
                "Agent",
                {
                    "subagent_type": "Explore",
                    "description": "Find the parser",
                    "prompt": prompt,
                    "run_in_background": True,
                },
            )
        )
        self.assertEqual(rows, [f"Agent: Explore\nFind the parser\n{prompt[:500]}"])

    def test_skill_keeps_its_name_and_args(self) -> None:
        self.assertEqual(
            self.claude(
                claude_tool_use(
                    "Skill", {"skill": "tylerbench", "args": "review the tagline"}
                )
            ),
            ["Skill: tylerbench\nreview the tagline"],
        )

    def test_ask_user_question_keeps_the_questions(self) -> None:
        rows = self.claude(
            claude_tool_use(
                "AskUserQuestion",
                {
                    "questions": [
                        {
                            "question": "Ship the trailer today?",
                            "header": "Ship",
                            "options": [{"label": "Yes"}],
                        },
                        {
                            "question": "Which cut?",
                            "header": "Cut",
                            "options": [{"label": "Long"}],
                        },
                    ]
                },
            )
        )
        self.assertEqual(rows, ["AskUserQuestion: Ship the trailer today?\nWhich cut?"])

    def test_an_mcp_tool_keeps_its_name_and_json_input(self) -> None:
        rows = self.claude(
            claude_tool_use(
                "mcp__computer-use__screenshot", {"display": "main", "scale": 0.5}
            )
        )
        self.assertEqual(
            rows, ['mcp__computer-use__screenshot: {"display":"main","scale":0.5}']
        )

    def test_a_tool_with_no_input_is_its_name(self) -> None:
        self.assertEqual(self.claude(claude_tool_use("ListAgents", {})), ["ListAgents"])

    def test_a_row_is_capped(self) -> None:
        (row,) = self.claude(claude_tool_use("Bash", {"command": "echo " + "y" * 5000}))
        self.assertEqual(len(row), recall.MAX_TOOL_ROW_CHARS)

    def test_a_result_is_left_out(self) -> None:
        rows = self.rows_of(
            claude_tool_use("Bash", {"command": "cat notes.txt"}),
            claude_tool_result("the whole file the command printed"),
        )
        self.assertEqual(rows, Counter({tool("Bash: cat notes.txt"): 1}))

    def test_a_denial_gets_a_line_naming_its_kind(self) -> None:
        rows = self.claude(
            claude_tool_use("Bash", {"command": "git reset --hard"}),
            claude_tool_result(
                "Denied by a hook", is_error=True, denial="permission-rule"
            ),
        )
        self.assertEqual(rows, ["Bash: git reset --hard", "denied: permission-rule"])

    def test_an_error_gets_a_line_saying_so(self) -> None:
        rows = self.claude(
            claude_tool_use("Bash", {"command": "false"}),
            claude_tool_result("Exit code 1", is_error=True),
        )
        self.assertEqual(rows, ["Bash: false", "error"])

    def test_tool_calls_sit_beside_what_was_said(self) -> None:
        rows = self.rows_of(
            claude_entry("please push it"),
            claude_tool_use("Bash", {"command": "git push"}),
            claude_entry("Pushed.", role="assistant"),
        )
        self.assertEqual(
            rows,
            Counter(
                {
                    ("user", "please push it"): 1,
                    tool("Bash: git push"): 1,
                    ("assistant", "Pushed."): 1,
                }
            ),
        )

    def test_a_request_blob_is_not_a_call(self) -> None:
        """Claude Code also logs what it sent the API, which repeats every call made so far."""
        blob: JSONObject = {
            "type": "api-request-blob",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_9",
                        "name": "Bash",
                        "input": {"command": "repeated"},
                    }
                ]
            },
        }
        self.assertEqual(self.claude(blob), [])

    def rows_of(self, *entries: JSONObject) -> Counter[Message]:
        self.corpus.claude_session(CLAUDE_ID, list(entries))
        return self.rows(CLAUDE_ID)


class CodexToolCalls(ToolCallCase):
    def codex(self, *entries: JSONObject) -> list[str]:
        self.corpus.codex_session(CODEX_UUID, [codex_meta(CODEX_UUID), *entries])
        return self.tool_rows(CODEX_UUID)

    def test_a_function_call_decodes_its_arguments(self) -> None:
        rows = self.codex(
            codex_response(
                {
                    "type": "function_call",
                    "name": "shell",
                    "call_id": "c1",
                    "arguments": json.dumps(
                        {"command": ["bash", "-lc", "ls src"], "workdir": "/w"}
                    ),
                }
            ),
            codex_response(
                {
                    "type": "function_call",
                    "name": "exec_command",
                    "call_id": "c2",
                    "arguments": json.dumps(
                        {"cmd": "rg parser", "yield_time_ms": 1000}
                    ),
                }
            ),
            codex_response(
                {
                    "type": "function_call",
                    "name": "update_plan",
                    "call_id": "c3",
                    "arguments": json.dumps({"plan": [{"step": "read"}]}),
                }
            ),
        )
        self.assertEqual(
            rows,
            [
                "exec_command: rg parser",
                "shell: bash -lc ls src",
                'update_plan: {"plan":[{"step":"read"}]}',
            ],
        )

    def test_a_custom_call_keeps_its_input_and_its_output_stays_out(self) -> None:
        rows = self.codex(
            codex_response(
                {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "call_id": "c1",
                    "input": 'text(await tools.exec_command({cmd:"cat README.md"}))',
                }
            ),
            codex_response(
                {
                    "type": "custom_tool_call_output",
                    "call_id": "c1",
                    "output": [
                        {"type": "input_text", "text": "the README the script printed"}
                    ],
                }
            ),
        )
        self.assertEqual(
            rows, ['exec: text(await tools.exec_command({cmd:"cat README.md"}))']
        )

    def test_each_command_a_script_ran_is_a_row_of_its_own(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "CommandExecution",
                    "id": "exec-1",
                    "command": ["/bin/zsh", "-lc", "rex session new Workers"],
                    "cwd": "file:///w",
                    "status": "completed",
                    "exit_code": 0,
                    "aggregated_output": "block:7",
                }
            )
        )
        self.assertEqual(
            rows, ["CommandExecution: /bin/zsh -lc rex session new Workers"]
        )

    def test_a_failed_or_declined_item_gets_a_line(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "CommandExecution",
                    "command": ["false"],
                    "status": "failed",
                    "exit_code": 1,
                }
            ),
            codex_item(
                {
                    "type": "CommandExecution",
                    "command": ["rm", "-rf", "/w"],
                    "status": "declined",
                }
            ),
        )
        self.assertEqual(
            rows,
            [
                "CommandExecution denied",
                "CommandExecution error",
                "CommandExecution: false",
                "CommandExecution: rm -rf /w",
            ],
        )

    def test_an_mcp_item_is_named_the_way_claude_names_one(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "McpToolCall",
                    "server": "computer-use",
                    "tool": "click",
                    "arguments": {"x": 3},
                    "status": "completed",
                    "result": {"content": [{"type": "text", "text": "clicked"}]},
                }
            )
        )
        self.assertEqual(rows, ['mcp__computer-use__click: {"x":3}'])

    def test_a_file_change_keeps_its_paths(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "FileChange",
                    "status": "completed",
                    "changes": {
                        "/w/install.sh": {
                            "type": "update",
                            "unified_diff": "@@ -1 +1 @@",
                        },
                        "/w/Brewfile": {
                            "type": "update",
                            "unified_diff": "@@ -2 +2 @@",
                        },
                    },
                }
            )
        )
        self.assertEqual(rows, ["FileChange: /w/install.sh /w/Brewfile"])

    def test_another_kind_of_item_keeps_its_input_without_its_output(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "Extension",
                    "id": "x",
                    "kind": "web.search",
                    "query": "matatirtha kunda",
                    "results": [{"title": "a result"}],
                }
            )
        )
        self.assertEqual(
            rows, ['Extension: {"kind":"web.search","query":"matatirtha kunda"}']
        )

    def test_message_items_are_not_calls(self) -> None:
        rows = self.codex(
            codex_item(
                {
                    "type": "AgentMessage",
                    "content": [{"type": "Text", "text": "said already"}],
                }
            ),
            codex_item(
                {
                    "type": "UserMessage",
                    "content": [{"type": "text", "text": "said already"}],
                }
            ),
            codex_item({"type": "Reasoning", "summary_text": []}),
        )
        self.assertEqual(rows, [])


class OtherSourcesToolCalls(ToolCallCase):
    def test_grok_decodes_its_arguments_and_leaves_results_out(self) -> None:
        self.corpus.grok_session(
            GROK_UUID,
            [
                grok_entry("find the parser"),
                grok_tool_call(
                    "run_terminal_command",
                    {"command": "rg parser", "description": "Search"},
                ),
                {
                    "type": "tool_result",
                    "tool_call_id": "call-1",
                    "content": "every line rg printed",
                },
                grok_tool_call(
                    "search_replace",
                    {"file_path": "/w/a.rs", "old_string": "a", "new_string": "b"},
                    call_id="call-2",
                ),
                {
                    "type": "backend_tool_call",
                    "kind": {
                        "tool_type": "web_search",
                        "action": {
                            "type": "search",
                            "query": "grok cli",
                            "sources": [{"type": "url", "url": "https://x.ai/cli"}],
                        },
                    },
                },
            ],
        )
        self.assertEqual(
            self.tool_rows(GROK_UUID),
            [
                "run_terminal_command: rg parser",
                "search_replace: /w/a.rs",
                'web_search: {"type":"search","query":"grok cli"}',
            ],
        )

    def test_antigravity_decodes_each_argument_and_marks_a_failed_step(self) -> None:
        self.corpus.antigravity_session(
            "traj-1",
            [
                antigravity_entry("list the audio"),
                antigravity_tool_call(
                    "run_command",
                    {"CommandLine": "fd -e mp3", "toolSummary": "List audio"},
                ),
                {
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "ERROR",
                    "created_at": "2026-01-01T00:00:00Z",
                    "error": "user denied permission to run command",
                    "content": "Encountered error",
                },
                antigravity_tool_call("view_file", {"AbsolutePath": "/w/README.md"}),
            ],
        )
        self.assertEqual(
            self.tool_rows("traj-1"),
            ["error", "run_command: fd -e mp3", "view_file: /w/README.md"],
        )

    def test_opencode_tool_parts_follow_their_message(self) -> None:
        self.corpus.opencode_session(
            "ses_tools",
            [
                ("user", ["fix it"]),
                (
                    "assistant",
                    [
                        "Looking.",
                        {
                            "type": "tool",
                            "tool": "bash",
                            "callID": "c1",
                            "state": {
                                "status": "completed",
                                "input": {"command": "cargo test"},
                                "output": "test output",
                            },
                        },
                        {
                            "type": "tool",
                            "tool": "read",
                            "callID": "c2",
                            "state": {
                                "status": "error",
                                "input": {"filePath": "/w/a.rs", "offset": 900},
                                "error": "Offset 900 is out of range",
                            },
                        },
                    ],
                ),
            ],
        )
        self.assertEqual(
            self.rows("ses_tools"),
            Counter(
                {
                    ("user", "fix it"): 1,
                    ("assistant", "Looking."): 1,
                    tool("bash: cargo test"): 1,
                    tool("read: /w/a.rs"): 1,
                    tool("read error"): 1,
                }
            ),
        )


class IncrementalToolCalls(ToolCallCase):
    def test_a_call_and_its_denial_read_in_different_passes_match_a_full_rebuild(
        self,
    ) -> None:
        """The case a resumed read meets whenever indexing runs while a tool is still running."""
        claude = self.corpus.claude_session(
            CLAUDE_ID,
            [claude_entry("start"), claude_tool_use("Bash", {"command": "sleep 60"})],
        )
        codex = self.corpus.codex_session(
            CODEX_UUID, [codex_meta(CODEX_UUID), codex_entry("start")]
        )
        index(self.corpus, self.db)
        self.corpus.write(
            claude,
            [
                claude_tool_result("interrupted", is_error=True, denial="interrupted"),
                claude_tool_use("Edit", {"file_path": "/w/a.py"}, tool_id="toolu_2"),
            ],
        )
        self.corpus.write(
            codex,
            [
                codex_item(
                    {
                        "type": "CommandExecution",
                        "command": ["false"],
                        "status": "failed",
                    }
                )
            ],
        )
        index(self.corpus, self.db)

        self.assertEqual(
            self.tool_rows(CLAUDE_ID),
            ["Bash: sleep 60", "Edit: /w/a.py", "denied: interrupted"],
        )
        assert_matches_full_rebuild(
            self, self.corpus, self.db, str(self.tmp / "rebuild.db")
        )


class SearchingToolCalls(ToolCallCase):
    """A session where the word is both said and run, and one where it is only run."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.corpus.claude_session(
            CLAUDE_ID,
            [
                claude_entry("the zebrafish report is ready"),
                claude_tool_use("Bash", {"command": "open zebrafish.html"}),
            ],
        )
        self.corpus.claude_session(
            "22222222-2222-2222-2222-222222222222",
            [
                claude_entry("nothing to see"),
                claude_tool_use("Bash", {"command": "rm zebrafish.html"}),
            ],
        )
        index(self.corpus, self.db)

    def search(self, tools: ToolRows) -> list[Result]:
        with pointed_at(self.corpus, self.db):
            conn = connect(self.db)
            try:
                return recall.search(conn, "zebrafish", Scope(tools=tools))
            finally:
                conn.close()

    def excerpts(self, tools: ToolRows) -> dict[str, str]:
        return {result.session_id[:2]: result.excerpt for result in self.search(tools)}

    def test_tool_calls_are_searched_by_default_and_tagged(self) -> None:
        excerpts = self.excerpts(ToolRows.INCLUDE)
        self.assertEqual(set(excerpts), {"11", "22"})
        self.assertEqual(excerpts["22"], "[tool] Bash: rm **zebrafish**.html")

    def test_no_tools_searches_only_what_was_said(self) -> None:
        self.assertEqual(
            self.excerpts(ToolRows.EXCLUDE), {"11": "the **zebrafish** report is ready"}
        )

    def test_tools_only_searches_only_tool_calls(self) -> None:
        self.assertEqual(
            self.excerpts(ToolRows.ONLY),
            {
                "11": "[tool] Bash: open **zebrafish**.html",
                "22": "[tool] Bash: rm **zebrafish**.html",
            },
        )

    def test_the_flags_reach_the_search_and_cannot_be_combined(self) -> None:
        out, _, code = self.run_main("zebrafish", "--tools-only")
        self.assertEqual(code, 0)
        self.assertIn("> [tool] Bash: open **zebrafish**.html", out)
        self.assertNotIn("report is ready", out)
        _, err, code = self.run_main("zebrafish", "--tools-only", "--no-tools")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)

    def run_main(self, *argv: str) -> tuple[str, str, int | str | None]:
        saved = sys.argv
        sys.argv = ["recall.py", *argv]
        out, err = io.StringIO(), io.StringIO()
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


class ReadSessionPrintsToolCalls(ToolCallCase):
    def test_tools_prints_each_call_after_its_turn_as_the_index_holds_it(self) -> None:
        path = self.corpus.claude_session(
            CLAUDE_ID,
            [
                claude_entry("push it"),
                claude_tool_use("Bash", {"command": "git push"}),
                claude_tool_result("rejected", is_error=True),
                claude_entry("It was rejected.", role="assistant"),
            ],
        )
        printed = list(read_session.iter_messages(str(path), tools=True))
        self.assertEqual(
            printed,
            [
                ("user", "push it"),
                tool("Bash: git push"),
                tool("error"),
                ("assistant", "It was rejected."),
            ],
        )
        self.assertEqual(Counter(printed), self.rows(CLAUDE_ID))

    def test_without_tools_it_prints_only_what_was_said(self) -> None:
        """agent_timeline reads sessions through it and treats every row as a turn."""
        path = self.corpus.claude_session(
            CLAUDE_ID,
            [claude_entry("push it"), claude_tool_use("Bash", {"command": "git push"})],
        )
        self.assertEqual(
            list(read_session.iter_messages(str(path))), [("user", "push it")]
        )

    def test_every_source_prints_the_rows_it_indexed(self) -> None:
        sessions = {
            CODEX_UUID: self.corpus.codex_session(
                CODEX_UUID,
                [
                    codex_meta(CODEX_UUID),
                    codex_entry("run it"),
                    codex_item(
                        {
                            "type": "CommandExecution",
                            "command": ["ls"],
                            "status": "failed",
                        }
                    ),
                ],
            ),
            GROK_UUID: self.corpus.grok_session(
                GROK_UUID,
                [
                    grok_entry("run it"),
                    grok_tool_call("run_terminal_command", {"command": "ls"}),
                ],
            ),
            "traj-1": self.corpus.antigravity_session(
                "traj-1",
                [
                    antigravity_entry("run it"),
                    antigravity_tool_call("run_command", {"CommandLine": "ls"}),
                ],
            ),
            "ses_1": self.corpus.opencode_session(
                "ses_1",
                [
                    (
                        "assistant",
                        [
                            "ran it",
                            {
                                "type": "tool",
                                "tool": "bash",
                                "state": {
                                    "status": "completed",
                                    "input": {"command": "ls"},
                                },
                            },
                        ],
                    )
                ],
            ),
        }
        index(self.corpus, self.db)
        _, indexed = contents(self.db)
        for session_id, path in sessions.items():
            with self.subTest(session=session_id):
                self.assertEqual(
                    Counter(read_session.iter_messages(str(path), tools=True)),
                    indexed[session_id],
                )


if __name__ == "__main__":
    unittest.main()
