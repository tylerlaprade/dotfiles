"""mirror.py copies another Mac's transcripts into this Mac's state folder, and recall searches the copy.

A fake rex on PATH stands in for the other Mac. It runs the commands recall would run there against a fake home
directory, and copies files out of that home for `rex cp`.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import cast, override
from unittest import mock

import mirror
import recall
from hosts import HostError
from support import Corpus, claude_entry, pointed_at

FAKE_REX = """#!/opt/homebrew/bin/python3
import json, os, shutil, subprocess, sys
from pathlib import Path

config = json.loads(Path(os.environ["FAKE_REX"]).read_text())
state = Path(os.environ["FAKE_REX"]).parent
words = sys.argv[1:]
host = None
if words[:1] == ["-S"]:
    host, words = words[1], words[2:]
home = Path(config["homes"].get(host, "/nonexistent"))
if words[:2] == ["hosts", "list"]:
    print(json.dumps({"hosts": [{"host": entry} for entry in config["hosts"]]}))
elif words[:2] == ["session", "ls"]:
    if host in config["unreachable"]:
        sys.exit(f"Error: cannot reach {host}")
    print(json.dumps({"sessions": [{"session_id": "session:1", "label": "Bosses"}]}))
elif words == ["server", "status", "--json"]:
    transport = "named_pipe" if host in config["windows"] else "unix"
    print(json.dumps({"listeners": [{"transport": transport}]}))
elif words[:2] == ["api", "call"] and "session.new_block" in words:
    block = json.loads(words[-1])
    (state / f"{host}.command").write_text(json.dumps(block["options"]["command"]))
    print(json.dumps({"block_id": "block:1"}))
elif words[:1] == ["wait"]:
    command = json.loads((state / f"{host}.command").read_text())
    done = subprocess.run(command, env={**os.environ, "HOME": str(home)}, capture_output=True, text=True)
    (state / f"{host}.output").write_text(done.stdout + done.stderr)
    print(json.dumps({"exit_code": done.returncode}))
    sys.exit(done.returncode)
elif words[:1] == ["capture"]:
    print((state / f"{host}.output").read_text())
elif words[:2] == ["api", "call"] and "block.close" in words:
    pass
elif words[:1] == ["cp"]:
    sources, destination = words[1:-1], words[-1]
    with (state / "copies").open("a") as copies:
        copies.write(json.dumps([host, sources, destination]) + "\\n")
    if destination.startswith(":"):
        target = home / destination.removeprefix(":")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sources[0], target)
        sys.exit(0)
    for source in sources:
        pattern = source.removeprefix(":")
        for origin in sorted(home.glob(pattern)):
            target = Path(destination) / origin.name if destination.endswith("/") else Path(destination)
            shutil.copy2(origin, target)
else:
    sys.exit(f"fake rex: unexpected {words}")
"""

HOSTS = [
    {"label": "air", "endpoints": ["https://air.example"]},
    {"label": "MacBook Air", "endpoints": ["https://air.example"]},
    {"label": "gaming", "endpoints": ["https://gaming.example"]},
    {"label": "self", "endpoints": ["https://self.example"]},
]
THIS_MAC = "This-Mac"
SESSION = "22222222-2222-2222-2222-222222222222"
OTHER_SESSION = "33333333-3333-3333-3333-333333333333"


class Mirror(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    tmp: Path
    corpus: Corpus
    db: str
    config: Path
    air_home: Path
    unreachable: list[str]

    @override
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.corpus = Corpus(self.tmp / "corpus")
        self.db = str(self.tmp / "index.db")
        self.air_home = self.tmp / "air-home"
        self.unreachable = []
        rex_bin = self.tmp / "bin"
        rex_bin.mkdir()
        (rex_bin / "rex").write_text(FAKE_REX)
        (rex_bin / "rex").chmod(0o755)
        self.config = self.tmp / "rex" / "config.json"
        self.config.parent.mkdir()
        environ = {
            "PATH": f"{rex_bin}:{os.environ['PATH']}",
            "FAKE_REX": str(self.config),
        }
        self.enterContext(mock.patch.dict(os.environ, environ))
        self.enterContext(mock.patch.object(recall, "this_mac", return_value=THIS_MAC))
        self.enterContext(
            mock.patch.object(mirror.socket, "gethostname", return_value=THIS_MAC)
        )
        state = self.tmp / "state"
        for module, name, value in (
            (mirror, "MIRROR_DIR", self.corpus.mirror),
            (mirror, "RECORD_DIR", state / "records"),
            (mirror, "STATE_DIR", state),
            (mirror, "LOCK_PATH", state / "mirror.lock"),
        ):
            self.enterContext(mock.patch.object(module, name, value))

    def write_config(self) -> None:
        self.config.write_text(
            json.dumps(
                {
                    "hosts": HOSTS,
                    "homes": {
                        "air": str(self.air_home),
                        "self": str(self.tmp / "self-home"),
                    },
                    "unreachable": self.unreachable,
                    "windows": ["gaming"],
                }
            )
        )

    def air_session(
        self, text: str, session_id: str = SESSION, mode: str = "a"
    ) -> Path:
        path = (
            self.air_home
            / ".claude"
            / "projects"
            / "-Users-tyler-Code"
            / f"{session_id}.jsonl"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode, encoding="utf-8") as handle:
            handle.write(json.dumps(claude_entry(text, cwd="/Users/tyler/Code")) + "\n")
        return path

    def mirror_air(self) -> mirror.Outcome:
        self.write_config()
        return mirror.mirror_host("air")

    def search(self, *argv: str) -> tuple[str, int | str | None]:
        saved = sys.argv
        sys.argv = ["recall.py", *argv]
        out = io.StringIO()
        try:
            with (
                pointed_at(self.corpus, self.db),
                redirect_stdout(out),
                redirect_stderr(io.StringIO()),
            ):
                try:
                    recall.main()
                except SystemExit as error:
                    return out.getvalue(), error.code
                return out.getvalue(), 0
        finally:
            sys.argv = saved

    def copied_files(self) -> list[str]:
        copies = self.config.parent / "copies"
        lines = copies.read_text().splitlines() if copies.exists() else []
        sources = [
            source
            for line in lines
            for source in cast("list[str]", json.loads(line)[1])
        ]
        return [
            source
            for source in sources
            if source.startswith(":") and "/export/" not in source
        ]

    def test_a_session_only_the_other_mac_has_is_found_while_it_is_unreachable(
        self,
    ) -> None:
        self.air_session("tribal wifi debugging knowledge")
        self.assertEqual(self.mirror_air().copied, 1)
        self.unreachable.append("air")
        self.write_config()
        out, code = self.search("wifi")
        self.assertEqual(code, 0)
        self.assertIn(SESSION, out)
        self.assertIn("[claude on air]", out)
        self.assertIn(str(self.corpus.mirror / "air" / ".claude" / "projects"), out)

    def test_a_repeated_run_copies_nothing(self) -> None:
        self.air_session("first")
        self.assertEqual(self.mirror_air().copied, 1)
        before = len(self.copied_files())
        self.assertEqual(self.mirror_air().copied, 0)
        self.assertEqual(len(self.copied_files()), before)

    def test_a_file_that_grew_is_copied_again_and_its_new_text_found(self) -> None:
        path = self.air_session("first")
        _ = self.mirror_air()
        self.air_session("a later turn about sandpaper")
        self.assertEqual(self.mirror_air().copied, 1)
        self.assertEqual(
            (self.corpus.mirror / "air" / path.relative_to(self.air_home)).read_text(),
            path.read_text(),
        )
        out, _ = self.search("sandpaper")
        self.assertIn(SESSION, out)

    def test_a_file_that_grew_is_appended_to_and_only_its_new_bytes_travel(
        self,
    ) -> None:
        path = self.air_session("first " * 50)
        _ = self.mirror_air()
        before = self.copied_files()
        self.air_session("a later turn")
        outcome = self.mirror_air()
        copy = self.corpus.mirror / "air" / path.relative_to(self.air_home)
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        self.assertEqual(self.copied_files(), before)
        self.assertEqual(outcome.copied, 1)
        self.assertLess(outcome.megabytes * 1e6, path.stat().st_size / 2)
        self.assertEqual(copy.stat().st_mtime_ns, path.stat().st_mtime_ns)

    def test_a_file_whose_start_changed_is_copied_whole_again(self) -> None:
        path = self.air_session("first " * 50)
        _ = self.mirror_air()
        before = self.copied_files()
        _ = self.air_session("rewritten " * 80, mode="w")
        self.assertEqual(self.mirror_air().copied, 1)
        copy = self.corpus.mirror / "air" / path.relative_to(self.air_home)
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        self.assertEqual(len(self.copied_files()), len(before) + 1)

    def test_a_transcript_rewritten_at_the_source_keeps_the_copy_it_replaces(
        self,
    ) -> None:
        path = self.air_session("the whole conversation " * 50)
        copy = self.corpus.mirror / "air" / path.relative_to(self.air_home)
        earlier: set[bytes] = set()
        for text in ("cut short", "started over " * 90):
            _ = self.mirror_air()
            earlier.add(copy.read_bytes())
            _ = self.air_session(text, mode="w")
        self.assertEqual(self.mirror_air().copied, 1)
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        kept = [each for each in copy.parent.iterdir() if each != copy]
        self.assertEqual({each.read_bytes() for each in kept}, earlier)
        self.assertEqual([each for each in kept if each.suffix == ".jsonl"], [])

    def test_one_file_that_cannot_be_read_does_not_stop_the_others(self) -> None:
        locked = self.air_session("private " * 50)
        other = self.air_session("open " * 50, OTHER_SESSION)
        _ = self.mirror_air()
        _ = self.air_session("more")
        _ = self.air_session("a later turn", OTHER_SESSION)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        with self.assertRaisesRegex(mirror.HostError, "1 folders did not copy"):
            _ = self.mirror_air()
        copy = self.corpus.mirror / "air" / other.relative_to(self.air_home)
        self.assertEqual(copy.read_bytes(), other.read_bytes())

    def test_the_total_to_copy_is_printed_before_copying(self) -> None:
        self.air_session("first " * 50)
        out = io.StringIO()
        with redirect_stdout(out):
            _ = self.mirror_air()
        self.assertRegex(out.getvalue(), r"air: will copy 1 files, 0\.\d MB")

    def test_a_file_deleted_at_the_source_stays_in_the_copy_and_in_search(self) -> None:
        path = self.air_session("remembered words")
        _ = self.mirror_air()
        path.unlink()
        self.assertEqual(self.mirror_air().copied, 0)
        out, _ = self.search("remembered")
        self.assertIn(SESSION, out)

    def test_the_original_is_never_changed(self) -> None:
        path = self.air_session("untouched")
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        _ = self.mirror_air()
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_the_opencode_database_is_copied_as_a_consistent_snapshot(self) -> None:
        database = self.air_home / ".local" / "share" / "opencode" / "opencode.db"
        database.parent.mkdir(parents=True)
        conn = sqlite3.connect(database)
        conn.execute(
            "CREATE TABLE session (id TEXT, time_updated INTEGER, time_created INTEGER)"
        )
        conn.execute("INSERT INTO session VALUES ('ses_air', 5, 5)")
        conn.commit()
        conn.close()
        self.assertEqual(self.mirror_air().copied, 1)
        copy = (
            self.corpus.mirror / "air" / ".local" / "share" / "opencode" / "opencode.db"
        )
        again = sqlite3.connect(copy)
        self.assertEqual(
            again.execute("SELECT id FROM session").fetchall(), [("ses_air",)]
        )
        again.close()

    def test_a_windows_host_and_this_mac_are_skipped(self) -> None:
        self.write_config()
        self.assertIn("Windows", mirror.mirror_host("gaming").note)
        (self.tmp / "self-home").mkdir()
        with mock.patch.object(
            mirror.socket, "gethostname", return_value=os.uname().nodename
        ):
            self.assertIn("this Mac", mirror.mirror_host("self").note)

    def test_an_unreachable_host_is_reported_as_not_reached(self) -> None:
        self.unreachable.append("air")
        self.write_config()
        with self.assertRaises(mirror.UnreachableError):
            _ = mirror.mirror_host("air")

    def test_a_manifest_path_that_leaves_the_copy_is_refused(self) -> None:
        rows = {
            "hostname": "Air",
            "entries": [
                {"destination": "../escape", "source": "x", "size": 1, "mtime_ns": 1}
            ],
        }
        with self.assertRaises(HostError):
            _ = mirror.entries_from(json.dumps(rows), "air")

    def test_a_live_search_of_a_reachable_host_does_not_list_its_copied_sessions_twice(
        self,
    ) -> None:
        path = f"/Users/air/.local/state/recall/hosts/{THIS_MAC}/.claude/projects/x/y.jsonl"
        result = recall.Result(
            SESSION, "claude", path, "/p", "", 1_796_400_000_000, "shared words", -1.0
        )
        listing = recall.Listing(
            "Air", "Found", 1, 1, [recall.Shown(result, transcript_gone=False)], "", 0
        )
        self.assertEqual(recall.without_copies_of(listing, None).shown, [])


if __name__ == "__main__":
    unittest.main()
