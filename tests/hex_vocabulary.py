# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the Hex sync on fake Macs, so nothing reads or writes this one's Hex."""

from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

from tests.lib.settings_mac import SettingsHome

REPOSITORY = Path(__file__).resolve().parents[1]

FAKE_HEX = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
arguments = sys.argv[1:]
if "HEX_CLOSED" in os.environ:
    print("hex: Hex is not running; run `hex start`", file=sys.stderr)
    sys.exit(3)
if arguments[0] == "settings":
    settings_path = Path(os.environ["LIVE"]) / "settings.json"
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {{}}
    if arguments[1] == "list":
        print(json.dumps({{"settings": [{{"key": key, "value": value, "writable": True}} for key, value in settings.items()]}}))
        sys.exit()
    updates = json.loads(Path(arguments[2]).read_text())
    if updates.keys() - settings.keys():
        sys.exit("Hex refused an unknown setting")
    settings_path.write_text(json.dumps(settings | updates))
    sys.exit()
path = Path(os.environ["LIVE"]) / "vocabulary.json"
entries = json.loads(path.read_text()) if path.exists() else []
command = arguments[1]
if command == "list":
    if "LIST_FAILS" in os.environ:
        sys.exit("Hex didn't answer in time")
    print(json.dumps({{"version": 6, "status": "vocabulary", "entries": entries}}))
    sys.exit()
term = arguments[2]
if term in os.environ.get("REFUSE_TERMS", "").split():
    sys.exit("Hex refused " + term)
if command == "remove":
    entries = [entry for entry in entries if entry["term"] != term]
else:
    found = next((entry for entry in entries if entry["term"] == term), None)
    if found is None:
        found = {{"term": term}}
        entries.append(found)
    if len(arguments) > 4:
        known = found.get("sounds_like", [])
        found["sounds_like"] = known + [spelling for spelling in arguments[4].split(",") if spelling not in known]
path.write_text(json.dumps(entries))
"""


@final
class Mac:
    def __init__(self, root: Path, host_name: str, role: str) -> None:
        self.repo = root / host_name / "repo"
        self.home = root / host_name / "home"
        self.live = root / host_name / "live"
        self.fakes = root / host_name / "fakes"
        self.private = self.home / "Code/dotfiles-private"
        for folder in (
            self.home,
            self.live,
            self.fakes,
            self.repo / "scripts/sync",
            self.repo / "scripts/bin",
            self.repo / "scripts/setup",
        ):
            folder.mkdir(parents=True)
        for script in REPOSITORY.glob("scripts/sync/*.py"):
            shutil.copy(script, self.repo / "scripts/sync" / script.name)
        shutil.copy(
            REPOSITORY / "scripts/bin/machine-role.sh",
            self.repo / "scripts/bin/machine-role.sh",
        )
        (self.repo / "scripts/setup/machines.conf").write_text(f"{host_name} {role}\n")
        for name, body in (
            ("hex", FAKE_HEX),
            ("scutil", f"#!/bin/bash\necho {host_name}\n"),
        ):
            (self.fakes / name).write_text(body)
            (self.fakes / name).chmod(0o755)

    def records(self, kind: str, key: str) -> list[Path]:
        return [
            path
            for path in self.home.rglob("*.plist")
            if (
                record := cast("dict[str, object]", plistlib.loads(path.read_bytes()))
            ).get("kind")
            == kind
            and record["key"] == key
        ]

    def clone_private(self) -> None:
        self.private.mkdir(parents=True)

    def run_sync(
        self, *arguments: str, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.repo / "scripts/sync/sync-hex.py"), *arguments],
            capture_output=True,
            text=True,
            check=False,
            env={
                "PATH": f"{self.fakes}:/usr/bin:/bin",
                "HOME": str(self.home),
                "LIVE": str(self.live),
                "PYTHONDONTWRITEBYTECODE": "1",
                **environment,
            },
        )

    def sync(self, *arguments: str) -> None:
        result = self.run_sync(*arguments)
        if result.returncode != 0:
            raise AssertionError(result.stderr)

    def set_live(self, vocabulary: dict[str, list[str]]) -> None:
        entries = [
            {"term": term} | ({"sounds_like": spellings} if len(spellings) > 0 else {})
            for term, spellings in vocabulary.items()
        ]
        (self.live / "vocabulary.json").write_text(json.dumps(entries))

    def live_vocabulary(self) -> dict[str, list[str]]:
        path = self.live / "vocabulary.json"
        entries: list[dict[str, str | list[str]]] = (
            json.loads(path.read_text()) if path.exists() else []
        )
        return {
            str(entry["term"]): sorted(entry.get("sounds_like", []))
            for entry in entries
        }

    def repo_file(self) -> Path:
        return self.private / "hex/vocabulary.json"

    def repo_vocabulary(self) -> dict[str, list[str]] | None:
        path = self.repo_file()
        return json.loads(path.read_text()) if path.exists() else None

    def pull_from(self, other: Mac) -> None:
        self.repo_file().parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(other.repo_file(), self.repo_file())


class VocabularyTest(SettingsHome):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.laptop: Mac = Mac(root, "Laptop", "personal")
        self.host: Mac = Mac(root, "Host", "agent")
        self.laptop.clone_private()
        self.host.clone_private()


@final
class WithoutThePrivateRepoTest(SettingsHome):
    def test_nothing_syncs_and_nothing_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            laptop = Mac(Path(directory), "Laptop", "personal")
            laptop.set_live({"Quillon": []})
            laptop.sync()
            self.assertIsNone(laptop.repo_vocabulary())
            self.assertFalse(
                (
                    laptop.home / ".local/state/dotfiles-sync/hex-vocabulary.json"
                ).exists()
            )


@final
class SettingsCompatibilityTest(VocabularyTest):
    def test_undo_checks_current_settings_and_backs_up_the_reversal(self) -> None:
        repo = self.host.repo / "scripts/setup/hex-settings.json"
        live = self.host.live / "settings.json"
        repo.write_text(json.dumps({"mode": True}))
        live.write_text(json.dumps({"mode": False}))
        self.host.sync()
        (record,) = self.host.records("hex", "mode")
        live.write_text(json.dumps({"mode": 1}))
        self.assertNotEqual(self.host.run_sync("--undo", str(record)).returncode, 0)
        self.assertEqual(live.read_text(), json.dumps({"mode": 1}))
        live.write_text(repo.read_text())
        self.host.sync("--undo", str(record))
        self.assertEqual(live.read_text(), json.dumps({"mode": False}))
        self.assertEqual(len(self.host.records("hex", "mode")), 2)

    def test_failed_backup_blocks_settings_and_vocabulary_writes(self) -> None:
        undo = self.host.home / ".local/state/dotfiles-sync/undo"
        undo.parent.mkdir(parents=True)
        undo.touch()
        repo = self.host.repo / "scripts/setup/hex-settings.json"
        live = self.host.live / "settings.json"
        repo.write_text(json.dumps({"mode": True}))
        live.write_text(json.dumps({"mode": False}))
        self.assertNotEqual(self.host.run_sync().returncode, 0)
        self.assertEqual(live.read_text(), json.dumps({"mode": False}))
        live.write_text(repo.read_text())
        self.host.repo_file().parent.mkdir()
        self.host.repo_file().write_text(json.dumps({"Quillon": []}))
        self.assertNotEqual(self.host.run_sync().returncode, 0)
        self.assertEqual(self.host.live_vocabulary(), {})

    def test_replay_options_are_private_and_routing_never_travels(self) -> None:
        (self.host.private / ".git").mkdir()
        live = self.host.live / "settings.json"
        test: dict[str, object] = {
            "capture.replay_hotkey": None,
            "labs.annotate_replay": True,
        }
        _ = live.write_text(json.dumps({**test, "capture.routing": {"apps": ["fake"]}}))
        self.host.sync()
        path = self.host.private / "settings/Hex.json"
        self.assertEqual(cast("dict[str,object]", json.loads(path.read_text())), test)
        self.assertFalse((self.host.repo / "scripts/setup/hex-settings.json").exists())
        _ = path.write_text(json.dumps({**test, "labs.annotate_replay": False}))
        self.host.sync()
        self.assertEqual(
            cast("dict[str,object]", json.loads(live.read_text())),
            {
                **test,
                "labs.annotate_replay": False,
                "capture.routing": {"apps": ["fake"]},
            },
        )

    def test_each_mac_applies_a_shared_setting_once_its_hex_supports_it(self) -> None:
        shared = {"indicator_position": "bottom", "labs.airpods_stereo": True}
        repo_settings = self.host.repo / "scripts/setup/hex-settings.json"
        live_settings = self.host.live / "settings.json"
        repo_settings.write_text(json.dumps(shared))
        live_settings.write_text(json.dumps({"indicator_position": "top"}))

        for _ in range(2):
            result = self.host.run_sync()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            live: object = json.loads(live_settings.read_text())
            self.assertEqual(live, {"indicator_position": "bottom"})
            self.assertEqual(repo_settings.read_text(), json.dumps(shared))

        live_settings.write_text(
            json.dumps({"indicator_position": "bottom", "labs.airpods_stereo": False})
        )
        self.host.sync()
        live = json.loads(live_settings.read_text())
        self.assertEqual(live, shared)
        self.assertEqual(repo_settings.read_text(), json.dumps(shared))


@final
class OneMacTest(VocabularyTest):
    def test_its_vocabulary_goes_to_the_private_repo(self) -> None:
        self.laptop.set_live({"Quillon": [], "Codex": ["codecs"]})
        self.laptop.sync()
        self.assertEqual(
            self.laptop.repo_vocabulary(), {"Quillon": [], "Codex": ["codecs"]}
        )

    def test_a_term_it_adds_later_reaches_the_repo(self) -> None:
        self.laptop.set_live({"Quillon": []})
        self.laptop.sync()
        self.laptop.set_live({"Quillon": [], "Muse": []})
        self.laptop.sync()
        self.assertEqual(self.laptop.repo_vocabulary(), {"Quillon": [], "Muse": []})

    def test_a_closed_hex_is_skipped_quietly_and_merged_once_open(self) -> None:
        self.laptop.set_live({"Quillon": []})
        self.laptop.sync()
        self.laptop.set_live({"Quillon": [], "Muse": []})
        result = self.laptop.run_sync(HEX_CLOSED="1")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.laptop.repo_vocabulary(), {"Quillon": []})
        self.laptop.sync()
        self.assertEqual(self.laptop.repo_vocabulary(), {"Quillon": [], "Muse": []})

    def test_a_running_hex_that_gives_no_list_is_reported(self) -> None:
        result = self.laptop.run_sync(LIST_FAILS="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("gave no list", result.stderr)

    def test_seeding_from_a_closed_hex_fails(self) -> None:
        result = self.laptop.run_sync("--seed", HEX_CLOSED="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nothing was seeded", result.stderr)


@final
class TwoMacsTest(VocabularyTest):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.laptop.set_live(
            {"Quillon": [], "Codex": ["codecs"], "dotfiles": [".files", "dot files"]}
        )
        self.laptop.sync()
        self.host.pull_from(self.laptop)

    def test_a_new_mac_takes_the_repos_terms_and_adds_its_own(self) -> None:
        self.host.set_live({"Ghostty": ["ghosty"]})
        self.host.sync()
        expected: dict[str, list[str]] = {
            "Quillon": [],
            "Codex": ["codecs"],
            "Ghostty": ["ghosty"],
            "dotfiles": [".files", "dot files"],
        }
        self.assertEqual(self.host.live_vocabulary(), expected)
        self.assertEqual(self.host.repo_vocabulary(), expected)

    def test_a_term_added_on_the_other_mac_arrives(self) -> None:
        self.host.sync()
        self.laptop.set_live(
            {**self.laptop.live_vocabulary(), "Queenspawn": ["queen spawn"]}
        )
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.live_vocabulary()["Queenspawn"], ["queen spawn"])

    def test_a_term_removed_on_the_other_mac_goes(self) -> None:
        self.host.sync()
        prior = self.host.records("hex-vocabulary", "dotfiles")
        self.laptop.set_live({"Quillon": [], "Codex": ["codecs"]})
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(
            self.host.live_vocabulary(), {"Quillon": [], "Codex": ["codecs"]}
        )

        (removal,) = set(self.host.records("hex-vocabulary", "dotfiles")) - set(prior)
        self.host.sync("--undo", str(removal))
        self.assertEqual(
            self.host.live_vocabulary()["dotfiles"], [".files", "dot files"]
        )

    def test_a_spelling_dropped_on_the_other_mac_goes(self) -> None:
        self.host.sync()
        self.laptop.set_live(
            {**self.laptop.live_vocabulary(), "dotfiles": ["dot files"]}
        )
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.live_vocabulary()["dotfiles"], ["dot files"])

    def test_a_change_on_either_mac_reaches_the_other(self) -> None:
        self.host.sync()
        self.host.set_live(
            {**self.host.live_vocabulary(), "Codex": ["codecs", "code X"], "Rex": []}
        )
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.live_vocabulary()["Codex"], ["code X", "codecs"])
        self.assertEqual(self.laptop.live_vocabulary()["Rex"], [])

    def test_when_both_change_a_term_the_newer_change_wins_on_both(self) -> None:
        self.host.sync()
        self.laptop.set_live(
            {**self.laptop.live_vocabulary(), "Codex": ["codecs", "co decks"]}
        )
        self.laptop.sync()
        self.host.set_live(
            {**self.host.live_vocabulary(), "Codex": ["codecs", "code X"]}
        )
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        for mac in (self.host, self.laptop):
            self.assertEqual(mac.live_vocabulary()["Codex"], ["code X", "codecs"])

    def test_a_seeded_mac_keeps_its_own_terms_until_it_changes_one(self) -> None:
        self.host.set_live({**self.laptop.live_vocabulary(), "Ghostty": ["ghosty"]})
        self.host.sync("--seed")
        self.host.sync()
        shared = self.laptop.live_vocabulary()
        self.assertEqual(self.host.repo_vocabulary(), shared)
        self.host.set_live(
            {**self.host.live_vocabulary(), "Ghostty": ["ghosty", "ghost tea"]}
        )
        self.host.sync()
        self.assertEqual(
            self.host.repo_vocabulary(), {**shared, "Ghostty": ["ghost tea", "ghosty"]}
        )

    def test_missing_store_and_mass_disappearance_keep_live_terms(self) -> None:
        self.host.sync()
        initial = self.host.live_vocabulary()
        self.host.repo_file().unlink()
        self.host.sync()
        self.assertEqual(self.host.live_vocabulary(), initial)
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.host.repo_file().write_text(json.dumps({"Quillon": []}))
        self.host.sync()
        self.assertEqual(self.host.live_vocabulary(), initial)

    def test_incomplete_live_entries_do_not_remove_repo_terms(self) -> None:
        self.host.sync()
        initial = self.host.repo_vocabulary()
        (self.host.live / "vocabulary.json").write_text(
            json.dumps(
                [{"term": "Quillon"}, {"term": "Codex", "sounds_like": ["codecs"]}, {}]
            )
        )
        self.assertNotEqual(self.host.run_sync().returncode, 0)
        self.assertEqual(self.host.repo_vocabulary(), initial)

    def test_undo_new_term_and_added_spelling(self) -> None:
        self.host.set_live({"Codex": []})
        self.host.sync()
        (term,) = self.host.records("hex-vocabulary", "Quillon")
        (spelling,) = self.host.records("hex-vocabulary", "Codex")
        self.host.sync("--undo", str(term))
        self.assertNotIn("Quillon", self.host.live_vocabulary())
        self.host.sync("--undo", str(spelling))
        self.assertEqual(self.host.live_vocabulary()["Codex"], [])
        self.assertEqual(len(self.host.records("hex-vocabulary", "Codex")), 3)
        self.assertNotEqual(self.host.run_sync("--undo", str(spelling)).returncode, 0)

    def test_bad_vocabulary_is_never_rewritten(self) -> None:
        path = self.host.repo_file()
        path.write_text('{"broken":null}')
        self.host.set_live({"Quillon": []})
        self.assertNotEqual(self.host.run_sync().returncode, 0)
        self.assertEqual(path.read_text(), '{"broken":null}')

    def test_a_refused_term_fails_the_run_and_lands_on_the_next(self) -> None:
        result = self.host.run_sync(REFUSE_TERMS="Quillon")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Quillon", result.stderr)
        self.assertNotIn("Quillon", self.host.live_vocabulary())
        self.host.sync()
        self.assertEqual(self.host.live_vocabulary()["Quillon"], [])


if __name__ == "__main__":
    unittest.main()
