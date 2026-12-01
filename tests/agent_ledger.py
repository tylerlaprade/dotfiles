from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import UTC, datetime
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, override

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence
    from types import ModuleType

REPOSITORY = Path(__file__).resolve().parents[1]
LEDGER = REPOSITORY / "scripts" / "agent-ledger.py"


def load_ledger() -> ModuleType:
    loader = SourceFileLoader("agent_ledger", str(LEDGER))
    spec = spec_from_loader("agent_ledger", loader)
    if spec is None:
        raise ImportError(LEDGER)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


class Session(Protocol):
    name: str


ledger = load_ledger()
find_session = cast(
    "Callable[[str | None, Mapping[str, str], Path, Path], Session]",
    ledger.find_session,
)
relabel = cast("Callable[..., list[str]]", ledger.relabel)
entry = cast("Callable[[dict[str, object]], dict[str, object]]", ledger.entry)
describe = cast("Callable[[dict[str, object], datetime], str]", ledger.describe)
one_line = cast("Callable[[str, str], str]", ledger.one_line)
parser = cast("Callable[[], argparse.ArgumentParser]", ledger.parser)


class SessionName(unittest.TestCase):
    claude: Path
    codex: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.claude = Path(folder.name) / "sessions"
        self.claude.mkdir()
        self.codex = Path(folder.name) / "session_index.jsonl"

    def find(self, environ: Mapping[str, str], as_name: str | None = None) -> str:
        return find_session(as_name, environ, self.claude, self.codex).name

    def test_claude_session_name_comes_from_its_pid_file(self) -> None:
        (self.claude / "123.json").write_text(
            json.dumps({"pid": 123, "sessionId": "abc", "name": "Hex"})
        )
        self.assertEqual(self.find({"CLAUDE_PID": "123"}), "Hex")

    def test_codex_thread_takes_its_latest_name(self) -> None:
        rows = [
            {"id": "t1", "thread_name": "First name"},
            {"id": "t2", "thread_name": "Other thread"},
            {"id": "t1", "thread_name": "Renamed"},
        ]
        self.codex.write_text(
            "\n".join(json.dumps(row) for row in rows) + '\n{"id": "t1", "thr'
        )
        self.assertEqual(self.find({"CODEX_THREAD_ID": "t1"}), "Renamed")

    def test_as_names_the_session_without_looking(self) -> None:
        self.assertEqual(self.find({}, "Grok helper"), "Grok helper")

    def test_a_session_with_no_name_is_refused(self) -> None:
        (self.claude / "123.json").write_text(json.dumps({"pid": 123}))
        with self.assertRaises(SystemExit):
            self.find({"CLAUDE_PID": "123"})
        with self.assertRaises(SystemExit):
            self.find({})


class Labels(unittest.TestCase):
    labels: Sequence[str] = ("owner:Hex", "project:dotfiles", "feedback")

    def test_new_owner_replaces_the_old_one(self) -> None:
        self.assertEqual(
            relabel(self.labels, owner="Flint"),
            ["project:dotfiles", "feedback", "owner:Flint"],
        )

    def test_waiting_is_added_and_removed(self) -> None:
        waiting = relabel(self.labels, waiting=True)
        self.assertEqual(waiting, [*self.labels, "waiting"])
        self.assertEqual(relabel(waiting, waiting=False), list(self.labels))
        self.assertEqual(relabel(waiting), waiting)


class Listing(unittest.TestCase):
    def issue(self, *labels: str, comments: Sequence[str] = ()) -> dict[str, object]:
        return {
            "number": 7,
            "title": "Post the OpenCode comment",
            "url": "https://github.com/tylerlaprade/agents/issues/7",
            "labels": [{"name": label} for label in labels],
            "updatedAt": "2026-11-28T12:00:00Z",
            "comments": [{"body": body} for body in comments],
        }

    def test_waiting_issue_shows_owner_age_and_what_it_waits_on(self) -> None:
        item = entry(
            self.issue(
                "owner:Hex",
                "project:hex",
                "waiting",
                comments=["Started", "Waits on Tyler's review\n\n— Hex"],
            )
        )
        self.assertEqual(
            describe(item, datetime(2026, 12, 1, 12, tzinfo=UTC)),
            "#7 [Hex] waiting in hex, quiet 3d: Post the OpenCode comment\n"
            "    latest: Waits on Tyler's review",
        )

    def test_feedback_without_owner_is_untriaged(self) -> None:
        item = entry(self.issue("feedback", "project:dotfiles"))
        self.assertEqual(item["status"], "untriaged feedback")
        self.assertIsNone(item["owner"])
        self.assertIsNone(item["latest"])


class Format(unittest.TestCase):
    def test_titles_and_reasons_are_one_short_line(self) -> None:
        self.assertEqual(one_line("  Done in abc1234 ", "reason"), "Done in abc1234")
        for text in ("", "two\nlines", "x" * 121):
            with self.assertRaises(SystemExit):
                one_line(text, "reason")

    def test_update_changes_status_only_when_asked(self) -> None:
        for flags, waiting in (
            ([], None),
            (["--waiting"], True),
            (["--working"], False),
        ):
            args = parser().parse_args(["update", "3", "note", *flags])
            self.assertIs(cast("bool | None", args.waiting), waiting)

    def test_feedback_needs_evidence(self) -> None:
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parser().parse_args(["feedback", "gh-background times out"])


if __name__ == "__main__":
    unittest.main()
