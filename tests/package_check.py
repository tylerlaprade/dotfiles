import io
import json
import os
import shlex
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import override
from unittest.mock import patch

from scripts import package_check as check

REPOSITORY = Path(__file__).resolve().parents[1]
COMMAND = REPOSITORY / "scripts/bin/compare-packages"


class PackageCheck(unittest.TestCase):
    root: Path
    manifest: Path
    lock: Path
    args: list[str]

    @override
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.manifest = self.root / "Cargo.toml"
        self.manifest.write_text('[package]\nname="test"')
        self.lock = self.root / "Cargo.lock"
        self.lock.write_text(self.crate("existing"))
        self.args = [
            "worker",
            "one",
            "--compare",
            str(self.manifest),
            "two",
            "draw one integer",
            "stdlib lacks a range sampler",
        ]

    @staticmethod
    def crate(name: str) -> str:
        return f'[[package]]\nname="{name}"\nversion="1"\nsource="registry+https://github.com/rust-lang/crates.io-index"\n'

    def invoke(self, args: list[str]) -> tuple[str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with (
            patch.object(sys, "argv", [str(COMMAND), *args]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            check.main()
        return out.getvalue(), err.getvalue()

    def test_empty_or_same_choice_never_resolves(self) -> None:
        with patch.object(check, "measure") as measure:
            for index, value in [(4, " "), (4, "one@2"), (5, ""), (6, " ")]:
                args = self.args.copy()
                args[index] = value
                with self.assertRaises(SystemExit):
                    self.invoke(args)
            measure.assert_not_called()

    def test_review_measures_each_change_against_original_lock(self) -> None:
        registry = self.root / "registry"
        index = "index.crates.io-test"
        for name in ("one", "two", "extra"):
            folder = registry / "src" / index / f"{name}-1"
            folder.mkdir(parents=True)
            (folder / "Cargo.toml").write_text('[package]\nlicense="MIT"')
            (folder / "build.rs").write_text("panic!();\n")
            (folder / "native.c").write_text("// header\nint value;\n")
            (folder / "lib.rs").write_text("unsafe fn sample() {}\n")
            cache = registry / "index" / index / ".cache"
            cache.mkdir(parents=True, exist_ok=True)
            (cache / name).write_bytes(b'{"pubtime":"2026-01-01"}\x00')

        def resolve(folder: Path, *args: str) -> str:
            self.assertNotEqual(folder, self.root)
            lock = folder / "Cargo.lock"
            if args[:2] == ("cargo", "add"):
                self.assertEqual(lock.read_text(), self.lock.read_text())
                lock.write_text(
                    lock.read_text()
                    + self.crate(args[2])
                    + (self.crate("extra") if args[2] == "one" else "")
                )
            else:
                self.assertEqual(args, ("cargo", "fetch", "--locked"))
            return ""

        with (
            patch.dict(os.environ, CARGO_HOME=str(self.root)),
            patch.object(check, "run", side_effect=resolve),
        ):
            command, summary = self.invoke(self.args)
            self.assertIn("one adds 2 packages to this project", summary)
            self.assertIn("two adds 1 package to this project", summary)
            self.assertIn("6 lines", summary)
            accepted = shlex.split(command)[1:]
            receipt, preview = self.invoke(accepted)
            self.assertEqual(summary, preview)
            self.assertIn('"unsafe":1', receipt)
            self.assertIn('"native":true', receipt)
            self.assertIn('"scripts":["build.rs"]', receipt)
            self.assertIn('"release":"2026-01-01"', receipt)
            self.assertIn('"license":"MIT"', receipt)
            (registry / "src" / index / "one-1/lib.rs").write_text("")
            with self.assertRaises(SystemExit):
                self.invoke(accepted)
        self.assertEqual(self.lock.read_text(), self.crate("existing"))

    def test_archive_scripts_are_only_data(self) -> None:
        data = io.BytesIO()
        with tarfile.open(mode="w", fileobj=data) as archive:
            for name, content in [
                ("package.json", json.dumps({"scripts": {"postinstall": "exit 42"}})),
                ("setup.py", "raise RuntimeError"),
                ("lib.js", "export default 1"),
            ]:
                member = tarfile.TarInfo("package/" + name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content.encode()))
        pkg = check.Package("test", "1")
        check.scan_archive(pkg, data.getvalue())
        self.assertEqual(pkg.scripts, ["postinstall", "setup.py"])
        self.assertEqual(pkg.lines, 2)

    def test_resolve_only(self) -> None:
        calls: list[tuple[str, ...]] = []

        def resolve(folder: Path, *args: str) -> str:
            calls.append(args)
            (folder / "package-lock.json").write_text('{"packages":{}}')
            (folder / "uv.lock").write_text("package=[]")
            (folder / "resolved.txt").touch()
            return ""

        with patch.object(check, "run", side_effect=resolve):
            for filename, spec in [
                ("package.json", "one"),
                ("requirements.txt", "one"),
                ("pyproject.toml", "one"),
                ("Package.swift", "https://example.org/one@1.0.0"),
            ]:
                manifest = self.root / filename
                manifest.touch()
                self.assertEqual(check.measure(manifest, spec), [])
        for args in calls:
            match args[0]:
                case "npm":
                    self.assertIn("--ignore-scripts", args)
                    self.assertIn("--package-lock-only", args)
                case "uv":
                    self.assertIn("--no-build", args)
                    if args[1] == "add":
                        self.assertIn("--no-sync", args)
                case "swift":
                    self.assertEqual(args[1], "package")
                    self.assertIn(args[2], {"resolve", "add-dependency"})
                case _:
                    self.fail(str(args))
