from __future__ import annotations

import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
SWEEP = REPOSITORY / "scripts/sync/cargo-sweep.sh"
CACHE = REPOSITORY / "scripts/sync/sweep_incremental.py"
SESSION = "s-aaaaaaaaaa-1111111"
BUILD = SESSION + "-" + "b" * 25
BLOBS = ("dep-graph.bin", "query-cache.bin", "work-products.bin")


@final
class CargoSweepTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.state = self.home / ".local/state"
        self.agents = self.state / "agents"
        cargo = self.home / ".cargo/bin/cargo"
        cargo.parent.mkdir(parents=True)
        cargo.write_text('#!/bin/bash\necho "$@" >> "$HOME/calls"\n')
        cargo.chmod(0o755)
        for project in ("train-game", "QueenspawnGames", "ordinary"):
            (self.home / "Code" / project).mkdir(parents=True)

    def profile(self, root: Path) -> Path:
        profile = root / "debug"
        build = profile / "incremental/demo-0000000000000" / BUILD
        build.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()
        (profile / "demo.d").write_text(f"{profile}/demo: src/main.rs\n")
        (profile / "demo").write_bytes(b"binary")
        (build.parent / (SESSION + ".lock")).touch()
        for name in BLOBS:
            (build / name).write_bytes(b"RSIC\x00\x00")
        (build / ("a" * 25 + ".o")).touch()
        return build

    def sweep(self, *recent: Path) -> None:
        for path in self.state.rglob("*"):
            if path not in recent:
                os.utime(path, (1, 1), follow_symlinks=False)
        subprocess.run([SWEEP], env={"HOME": str(self.home)}, check=True, timeout=20)

    def test_no_agent_state(self) -> None:
        self.sweep()
        self.assertFalse(self.state.exists())

    def test_only_compiler_data_in_cold_external_builds(self) -> None:
        builds = [
            self.profile(self.agents / "job/custom"),
            self.profile(self.state / "go2rust-example/output"),
        ]
        for build in builds:
            (build.parents[2] / "receipt.log").write_text("keep")
        before = set(self.state.rglob("*"))
        self.sweep()
        self.assertEqual(
            before - set(self.state.rglob("*")),
            {build / name for build in builds for name in BLOBS},
        )
        calls = (self.home / "calls").read_text()
        self.assertNotIn("train-game", calls)
        self.assertIn("sweep --recursive --hidden --time 14", calls)
        self.assertIn("sweep --time 14 ", calls)

    def test_keep_unproven_busy_recent_and_linked_files(self) -> None:
        self.profile(self.state / "other")
        self.profile(self.agents / "fixtures/sample")
        recent = self.profile(self.agents / "recent")
        reused = self.profile(self.agents / "reused")
        checkout = self.profile(self.agents / "checkout")
        (checkout.parents[3] / ".git").touch()
        working = self.profile(self.agents / "working")
        (working.parent / (SESSION + "-working")).mkdir()
        shared = self.profile(self.agents / "shared")
        (self.home / "saved").hardlink_to(shared / BLOBS[1])
        partial = self.profile(self.agents / "partial")
        (partial / BLOBS[0]).unlink()
        custom = self.profile(self.agents / "custom")
        (custom / BLOBS[1]).write_text("source")
        copied = self.profile(self.agents / "copy")
        (copied.parents[2] / "demo.d").write_text("elsewhere: src/main.rs")
        linked = self.profile(self.home / "outside")
        (self.agents / "link").symlink_to(self.home / "outside")
        mixed = self.profile(self.agents / "mixed")
        (mixed / BLOBS[2]).unlink()
        (mixed / BLOBS[2]).symlink_to(linked / BLOBS[2])
        active = self.profile(self.agents / "active")
        paused = self.profile(self.agents / "paused")
        before = set(self.home.rglob("*"))
        with (
            (active.parents[2] / ".cargo-build-lock").open("rb") as cargo,
            (paused.parent / (SESSION + ".lock")).open("rb") as rustc,
        ):
            for lock in (cargo, rustc):
                fcntl.flock(lock, fcntl.LOCK_SH)
            self.sweep(recent / BLOBS[0], reused.parents[2] / "demo.d")
        self.assertFalse(before - set(self.home.rglob("*")))
