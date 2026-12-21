from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import override

import read_session
import recall
from recall import JSONObject
from support import Corpus, assert_matches_full_rebuild, contents, index

SESSION = "11111111-2222-4333-8444-555555555555"


def envelope(payload_type: str, payload: JSONObject, sequence: int = 1) -> JSONObject:
    return {
        "id": f"event-{sequence}",
        "stream": {"kind": "session", "id": SESSION},
        "recorded_at": 1_800_000_000_000_000 + sequence * 1_000_000,
        "payload_type": payload_type,
        "payload": payload,
    }


def run_event(event: JSONObject, sequence: int = 1) -> JSONObject:
    return envelope(
        "runtime.session",
        {"kind": "run", "run_id": "run-one", "event": event},
        sequence,
    )


class MuseHistory(unittest.TestCase):
    corpus: Corpus
    path: Path
    database: Path

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.corpus = Corpus(temporary.name)
        self.path = self.corpus.muse / "2026/12/09" / SESSION / "session.jsonl"
        self.database = Path(temporary.name) / "index.db"

    def test_canonical_session_and_conversation_survive_snapshot_noise(self) -> None:
        entries: list[JSONObject] = [
            {"retained_frame": "transaction", "children": [{"text": "snapshot only"}]},
            envelope(
                "runtime.session.metadata",
                {"kind": "metadata", "record": {"workspace_root": "/work/project"}},
            ),
            run_event({"kind": "started", "prompt": "Check this change"}, 2),
            envelope(
                "runtime.retained_fact",
                {"model_messages": [{"role": "user", "content": "Check this change"}]},
            ),
            run_event({"kind": "output_delta", "text": "partial"}, 3),
            run_event({"kind": "assistant_message_committed", "text": "Checked."}, 4),
            run_event({"kind": "terminal", "terminal": "completed"}, 5),
        ]
        self.corpus.write(self.path, entries)
        parsed = recall.parse_muse_session(str(self.path), 0, [])
        if parsed is None:
            self.fail("Muse session was not parsed")
        self.assertEqual(parsed.metadata.session_id, SESSION)
        self.assertEqual(parsed.metadata.project, "/work/project")
        self.assertEqual(
            parsed.messages, [("user", "Check this change"), ("assistant", "Checked.")]
        )
        self.assertEqual(
            list(read_session.iter_messages(str(self.path))), parsed.messages
        )
        self.assertEqual(read_session.detect_format(str(self.path)), "muse")

    def test_billing_failure_is_not_an_assistant_answer(self) -> None:
        self.corpus.write(
            self.path,
            [
                run_event({"kind": "started", "prompt": "Check billing"}),
                run_event(
                    {
                        "kind": "terminal",
                        "terminal": "failed",
                        "reason": "HTTP 402 billing_error",
                    },
                    2,
                ),
            ],
        )
        self.assertEqual(
            list(read_session.iter_messages(str(self.path))),
            [("user", "Check billing")],
        )

    def test_native_tool_calls_are_indexed_once_and_results_are_not_answers(
        self,
    ) -> None:
        self.corpus.write(
            self.path,
            [
                run_event({"kind": "started", "prompt": "Read the probe"}),
                run_event(
                    {
                        "kind": "assistant_tool_calls_committed",
                        "tool_calls": [
                            {
                                "name": "read_file",
                                "args": '{"path":"probe.txt"}',
                                "call_id": "call-one",
                            },
                            {
                                "name": "bash",
                                "args": '{"command":"pwd"}',
                                "call_id": "call-two",
                            },
                        ],
                    },
                    2,
                ),
                run_event(
                    {
                        "kind": "tool_result_batch_committed",
                        "results": [
                            {
                                "text": "tool failed: this text is not an assistant reply",
                                "tool_call_id": "call-one",
                            },
                        ],
                    },
                    3,
                ),
            ],
        )
        parsed = recall.parse_muse_session(str(self.path), 0, [])
        if parsed is None:
            self.fail("Muse session was not parsed")
        expected = [
            ("user", "Read the probe"),
            ("tool", "read_file: probe.txt"),
            ("tool", "bash: pwd"),
        ]
        self.assertEqual(parsed.messages, expected)
        self.assertEqual(
            list(read_session.iter_messages(str(self.path), tools=True)), expected
        )

    def test_appended_native_events_match_a_full_rebuild(self) -> None:
        self.corpus.write(
            self.path,
            [
                envelope(
                    "runtime.session.metadata",
                    {"kind": "metadata", "record": {"workspace_root": "/work/project"}},
                ),
                run_event({"kind": "started", "prompt": "first"}, 2),
            ],
        )
        index(self.corpus, self.database)
        self.corpus.write(
            self.path,
            [run_event({"kind": "assistant_message_committed", "text": "answer"}, 3)],
        )
        index(self.corpus, self.database)
        assert_matches_full_rebuild(
            self, self.corpus, self.database, self.database.with_name("rebuilt.db")
        )
        _, messages = contents(self.database)
        self.assertEqual(
            dict(messages[SESSION]), {("user", "first"): 1, ("assistant", "answer"): 1}
        )
