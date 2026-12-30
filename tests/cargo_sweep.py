from __future__ import annotations

import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest.mock import patch

from scripts.sync import sweep_incremental as sweep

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

    def toolchain(self, name: str, version: str) -> None:
        rustc = self.home / ".rustup/toolchains" / name / "bin/rustc"
        rustc.parent.mkdir(parents=True)
        rustc.write_text(f"#!/bin/bash\necho 'rustc {version}'\n")
        rustc.chmod(0o755)

    def checkout(self, checkout_name: str, version: str, target: str = "") -> Path:
        root = self.home / "Code" / checkout_name
        (root / ".git").mkdir(parents=True)
        cache = root / ".cargo-target"
        cache.mkdir()
        (cache / "CACHEDIR.TAG").write_text(
            "Signature: 8a477f597d28d172789f06886806bc55\n"
        )
        build = self.profile(cache / target)
        for lock in (".cargo-lock", ".cargo-artifact-lock"):
            (build.parents[2] / lock).touch()
        for name in BLOBS:
            (build / name).write_bytes(
                b"RSIC\0\0" + bytes([len(version)]) + version.encode()
            )
        return build

    def test_retired_compiler_in_registered_checkouts_only(self) -> None:
        current = "1.92.0 (aaaaaaaaa 2025-12-01)"
        old = "1.91.0 (bbbbbbbbb 2025-11-01)"
        pinned = "1.90.0 (ccccccccc 2025-10-01)"
        nightly = "1.88.0-nightly (ddddddddd 2025-09-01)"
        self.toolchain("stable-host", current)
        self.toolchain("nightly-host", nightly)
        self.toolchain("1.90.0-host", pinned)
        project = "QueenspawnGames"
        primary = self.checkout(project, old)
        clone = self.checkout(
            f".worktrees/{project}/clone", old, "aarch64-unknown-linux-gnu"
        )
        (clone.parents[2] / "demo.d").write_text(
            f"{self.home}/Code/{project}/.cargo-target/aarch64-unknown-linux-gnu/debug/demo: src/main.rs"
        )
        missing = self.checkout(project + "-missing", old)
        (missing.parents[3] / "CACHEDIR.TAG").unlink()
        self.checkout(project + "-current", current)
        self.checkout(project + "-mixed", old).joinpath(BLOBS[1]).write_bytes(
            (primary / BLOBS[0]).read_bytes().replace(b"1.91", b"1.92")
        )
        self.checkout(project + "-unregistered", old)
        self.checkout(project + "-pinned", pinned)
        self.checkout(project + "-nightly", nightly)
        self.checkout(project + "-unknown", "unknown")
        self.checkout("train-game", old)
        self.checkout(project + "-override", old)
        (self.home / "Code" / (project + "-override") / "rust-toolchain.toml").touch()
        busy = self.checkout(project + "-busy", old)
        self.checkout(project + "-hot", old)
        git = self.home / ".cargo/bin/git"
        git.write_text("""#!/bin/bash
for root in "$HOME"/Code/QueenspawnGames* "$HOME"/Code/.worktrees/QueenspawnGames/*; do
  [[ "$root" == *-unregistered ]] && continue
  printf 'worktree %s\\0HEAD abcd\\0\\0' "$root"
done
""")
        git.chmod(0o755)
        for path in (self.home / "Code").rglob("*"):
            if "-hot" not in str(path):
                os.utime(path, (1, 1))
        before = set(self.home.rglob("*"))
        with (busy.parents[2] / ".cargo-artifact-lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.sweep()
        self.assertEqual(
            before - set(self.home.rglob("*")),
            {b / n for b in (primary, clone) for n in BLOBS},
        )

    def test_report_cold_metadata_once_even_if_profile_busy(self) -> None:
        version = b"1.91.0 (bbbbbbbbb 2025-11-01)"
        tools = sweep.Compilers((1, 92, 0), {b"1.92.0"})
        build = self.checkout("QueenspawnGames", version.decode())
        profile = build.parents[2]
        cache = profile.parent
        unit = "0123456789abcdef"
        out = profile / "build/demo" / unit / "out"
        out.mkdir(parents=True)
        compiler = b"rustc " + version
        header = b"rust\0\0\0\x0c" + bytes(32) + bytes([len(compiler)]) + compiler
        metadata = out / f"libdemo-{unit}.rmeta"
        metadata.write_bytes(header)
        (out / f"libother-{unit}.rmeta").write_bytes(header.replace(b"\x0c", b"\x0d"))
        (out / "receipt.log").write_bytes(header)
        self.assertEqual(sweep.metadata_identity(header), version)
        self.assertEqual(sweep.metadata_identity(header[:-1]), b"")
        with (
            patch.object(sweep, "checkouts", return_value=[cache]),
            patch.object(sweep.subprocess, "run") as send,
            (profile / ".cargo-lock").open("rb") as lock,
        ):
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.assertEqual(sweep.sweep_projects(cache.parent, tools), 0)
            send.assert_not_called()
            with patch.object(sweep, "GIB", len(header)):
                for _ in range(2):
                    self.assertEqual(sweep.sweep_projects(cache.parent, tools), 0)
            send.assert_called_once()
            self.assertIn("1.00 GiB", str(send.call_args))
        self.assertEqual(metadata.read_bytes(), header)
        self.assertTrue((build / BLOBS[0]).exists())

    def test_unreadable_compiler_keeps_all_caches(self) -> None:
        build = self.checkout("QueenspawnGames", "1.90.0 (aaaaaaaaa 2025-10-01)")
        self.toolchain("stable-host", "1.92.0 (bbbbbbbbb 2025-12-01)")
        (self.home / ".rustup/toolchains/incomplete").mkdir()
        self.sweep()
        self.assertTrue((build / BLOBS[0]).exists())

    def test_failure_to_remove_eligible_data_reaches_the_job(self) -> None:
        build = self.profile(self.agents / "cold")
        for path in self.state.rglob("*"):
            os.utime(path, (1, 1))
        with (
            patch.object(sweep.os, "unlink", side_effect=PermissionError),
            self.assertRaisesRegex(RuntimeError, "Could not remove Rust cache"),
        ):
            sweep.sweep(self.state)
        self.assertTrue((build / BLOBS[0]).exists())
