from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/sync"))

import antigravity_rules as agy
import instruction_coverage as coverage

if sys.platform == "darwin":
    from scripts.agent_session import Harness

REPOSITORY = Path(__file__).resolve().parents[1]
SHARED = REPOSITORY / ".agents/AGENTS.md"
SYNC = REPOSITORY / "scripts/sync/sync-dotfiles.sh"
PROFILE = REPOSITORY / "scripts/setup/codex-worker.config.toml"


class InstructionCoverage(unittest.TestCase):
    home: Path
    repo: Path
    child: Path

    @override
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.repo = self.home / "workspace"
        self.child = self.repo / "nested"
        self.child.mkdir(parents=True)

    def test_snapshot_and_local_project_chains_fit_codex(self) -> None:
        settings = coverage.json_settings(coverage.CARRIED)
        limit = coverage.codex_limit(settings)
        self.assertIn(
            "scripts/sync/instruction_coverage.py --snapshot || failed=1",
            (REPOSITORY / "scripts/ci/quick-checks.sh").read_text(),
        )
        self.assertEqual(
            coverage.config_changes(PROFILE, tomllib.loads(PROFILE.read_text())), []
        )
        self.assertTrue(coverage.contents(REPOSITORY / "AGENTS.md"))
        for repo in sorted(coverage.roots(Path.home() / "Code") | {REPOSITORY}):
            with self.subTest(repo=repo):
                self.assertEqual(coverage.project_issues(repo, limit, live=False), [])

    def test_client_settings_can_hide_the_shared_or_project_guide(self) -> None:
        for folder in (".claude", ".grok"):
            (self.home / folder).mkdir()
        _ = (self.home / ".claude/settings.json").write_text("{}")
        _ = (self.home / ".grok/config.toml").write_text(
            "[compat.claude]\nagents = true\n"
        )
        self.assertEqual(len(coverage.settings_issues(self.home)), 2)

    def test_snapshot_delivery(self) -> None:
        sync = SYNC.read_text()
        self.assertIn(
            'reported_step "instruction coverage" "$DOTFILES/scripts/sync/instruction_coverage.py"',
            sync,
        )
        self.assertIn('link_tree "$dir" "$HOME/.config/$(basename "$dir")"', sync)
        self.assertTrue((REPOSITORY / ".config/muse/AGENTS.md").samefile(SHARED))
        for target in (
            coverage.LINKS["CODEX"],
            coverage.LINKS["GROK"],
            coverage.LINKS["CLAUDE"],
            str(agy.SHARED),
        ):
            self.assertIn(f'link "$DOTFILES/{agy.SHARED}" "$HOME/{target}"', sync)
        self.assertFalse((REPOSITORY / ".config/opencode/AGENTS.md").exists())
        for path in {*coverage.LINKS.values(), str(agy.SHARED)}:
            dest = self.home / path
            dest.parent.mkdir(parents=True)
            dest.symlink_to(SHARED)
        for rule in REPOSITORY.glob(".claude/rules/**/*.md"):
            target = self.home / rule.relative_to(REPOSITORY)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(rule)
        parts = agy.rendered(REPOSITORY)
        self.assertIn(b"Gemini Helium", parts[agy.SECOND])
        self.assertEqual(
            b"".join(parts.values()),
            SHARED.read_bytes()
            + b"\n"
            + (REPOSITORY / ".gemini/antigravity-cli/presentation.md").read_bytes(),
        )
        for path, data in parts.items():
            (self.home / path).parent.mkdir(parents=True, exist_ok=True)
            _ = (self.home / path).write_bytes(data)
        self.assertEqual(coverage.global_issues(REPOSITORY, self.home), [])
        _ = (self.home / agy.FIRST).write_bytes(SHARED.read_bytes())
        (self.home / agy.SECOND).unlink()
        (self.home / coverage.LINKS["MUSE"]).unlink()
        (self.home / coverage.OPEN_CODE).parent.mkdir()
        _ = (self.home / coverage.OPEN_CODE).write_text("override")
        _ = (self.home / ".codex/AGENTS.override.md").write_text("override")
        self.assertEqual(len(coverage.global_issues(REPOSITORY, self.home)), 5)

    def test_nested_override_replaces_only_its_own_folder_in_bytes(self) -> None:
        _ = (self.repo / "AGENTS.md").write_bytes(b"root")
        _ = (self.child / "AGENTS.md").write_bytes(b"overridden")
        override = self.child / "AGENTS.override.md"
        _ = override.write_text("é")
        self.assertEqual(coverage.project_bytes(self.repo, self.child), 6)
        self.assertEqual(coverage.project_issues(self.repo, 6, live=False), [])
        self.assertIn("Codex", coverage.project_issues(self.repo, 5, live=False)[0])
        _ = override.write_text("")
        with self.assertRaisesRegex(ValueError, "Empty instruction"):
            _ = coverage.project_issues(self.repo, 6, live=False)

    def test_codex_previous_default_drops_child(self) -> None:
        _ = (self.repo / "AGENTS.md").write_bytes(b"r" * 32768)
        _ = (self.child / "AGENTS.md").write_text("nested")
        self.assertIn(
            "nested",
            coverage.project_issues(self.repo, coverage.codex_limit({}), live=False)[0],
        )
        self.assertEqual(
            coverage.project_issues(
                self.repo,
                coverage.codex_limit(coverage.json_settings(coverage.CARRIED)),
                live=False,
            ),
            [],
        )
        self.assertTrue(
            coverage.config_changes(PROFILE, {"project_doc_max_bytes": 32768})
        )

    def test_untracked_and_missing_guides(self) -> None:
        _ = subprocess.run(["git", "init", "--quiet"], cwd=self.repo, check=True)
        _ = (self.child / "AGENTS.md").write_text("nested")
        self.assertIn(
            self.child / "AGENTS.md", coverage.inputs(self.repo, untracked=True)
        )
        self.assertIn(
            "Missing",
            coverage.project_issues(self.repo, 6, live=True, require_root=True)[0],
        )
        _ = subprocess.run(
            ["git", "add", "nested/AGENTS.md"], cwd=self.repo, check=True
        )
        (self.child / "AGENTS.md").unlink()
        with self.assertRaises(FileNotFoundError):
            _ = coverage.project_issues(self.repo, 6, live=False)
        (self.home / "linked").mkdir()
        _ = (self.home / "linked/.git").write_text("gitdir: separate")
        self.assertEqual(coverage.roots(self.home), {self.repo, self.home / "linked"})

    def test_antigravity_limits_and_scopes(self) -> None:
        root = self.repo / "AGENTS.md"
        full = "é".encode() * 12000
        self.assertEqual(coverage.rule_issues(root, full), [])
        self.assertIn("24000", coverage.rule_issues(root, full + b"x")[0])
        self.assertIn("include", coverage.rule_issues(root, b"@[guide](guide.md)")[0])
        rules = {
            root: 100,
            self.repo / ".agents/AGENTS.md": 10,
            self.child / "GEMINI.md": 20,
            self.repo / "other/AGENTS.md": 5,
        }
        self.assertEqual(
            coverage.combined_sizes(rules, 1000),
            {self.repo: 1110, self.child: 1130, self.repo / "other": 1115},
        )

    def test_workspace_includes_parents_but_requires_a_separate_child_root(
        self,
    ) -> None:
        (self.repo / ".git").mkdir()
        root = self.repo / "AGENTS.md"
        child = self.child / "AGENTS.md"
        _ = root.write_text("root")
        _ = child.write_text("a" * 24001)
        self.assertEqual(coverage.launch_rules(self.repo), {root})
        self.assertEqual(coverage.launch_rules(self.child), {root, child})
        self.assertEqual(coverage.launch_issues([self.repo]), [])
        self.assertIn("24000", coverage.launch_issues([self.repo, self.child])[0])
        link = self.repo / "GEMINI.md"
        link.symlink_to(root)
        self.assertEqual(coverage.unique_size({link: 4, root: 4}), 4)

    def test_new_versions_require_evidence_except_for_the_offline_render(self) -> None:
        folder = self.home / ".local/bin"
        folder.mkdir(parents=True)
        (folder / "claude").symlink_to(coverage.REVIEWED["CLAUDE"])
        grok = folder / f"grok-{coverage.REVIEWED['GROK']}-macos-aarch64"
        grok.touch()
        (folder / "grok").symlink_to(grok)
        muse = folder / ".muse-version"
        _ = muse.write_text(coverage.REVIEWED["MUSE"])

        def version(
            command: list[Path | str], **_options: object
        ) -> subprocess.CompletedProcess[str]:
            installed = {
                folder / "agy": coverage.REVIEWED["ANTIGRAVITY"],
                self.home / ".opencode/bin/opencode": "opencode v"
                + coverage.REVIEWED["OPENCODE"],
            }
            return subprocess.CompletedProcess(command, 0, installed[Path(command[0])])

        with mock.patch.object(coverage.subprocess, "run", side_effect=version):
            self.assertEqual(coverage.version_issues(self.home), [])
            _ = muse.write_text("changed")
            self.assertIn("MUSE", coverage.version_issues(self.home)[0])

    def test_a_broken_worker_link_does_not_hide_other_codex_problems(self) -> None:
        config = self.home / ".codex"
        config.mkdir()
        _ = (config / "config.toml").write_text("project_doc_max_bytes = 32768\n")
        broken = config / "worker-a.config.toml"
        broken.symlink_to(self.home / "gone.config.toml")
        changed = config / "worker-b.config.toml"
        _ = changed.write_text("project_root_markers = []\n")
        with mock.patch.object(coverage, "codex_render", return_value=False) as render:
            problems = coverage.codex_issues(self.home, 32768)
        render.assert_called_once()
        self.assertEqual(len(problems), 3)
        self.assertIn(str(broken), problems[0])
        self.assertIn("project_root_markers", problems[1])
        self.assertIn("prompt-input", problems[2])

    def test_codex_render_detects_one_missing_byte(self) -> None:
        ends = iter((None, -1))

        def render(
            _command: list[str], *, cwd: Path, **_options: object
        ) -> subprocess.CompletedProcess[bytes]:
            text = (
                SHARED.read_text().strip()
                + "\n\n--- project-doc ---\n\n"
                + (cwd.parent / "AGENTS.md").read_text()
                + "\n\n"
                + (cwd / "AGENTS.override.md").read_text()
            )
            reply = [{"role": "user", "content": [{"text": text[: next(ends)]}]}]
            return subprocess.CompletedProcess(_command, 0, json.dumps(reply).encode())

        with mock.patch.object(coverage.subprocess, "run", side_effect=render):
            self.assertTrue(coverage.codex_render(SHARED, 32768))
            self.assertFalse(coverage.codex_render(SHARED, 32768))

    @unittest.skipUnless(
        sys.platform == "darwin", "The session inventory reads macOS process metadata"
    )
    def test_every_harness_has_a_loader_check_or_review_boundary(self) -> None:
        self.assertEqual({item.name for item in Harness}, {*coverage.REVIEWED, "CODEX"})


class ProjectGuides(unittest.TestCase):
    repo: Path
    child: Path
    root: Path
    nested: Path

    @override
    def setUp(self) -> None:
        clean_env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("GIT_")
        }
        clean_env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.enterContext(mock.patch.dict(os.environ, clean_env, clear=True))
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.child = self.repo / "nested folder"
        self.child.mkdir()
        self.root = self.repo / "AGENTS.md"
        self.nested = self.child / "AGENTS.md"
        _ = subprocess.run(["git", "init", "--quiet"], cwd=self.repo, check=True)

    def test_unborn_branch_uses_current_files_and_index(self) -> None:
        self.assertEqual(coverage.target_guides([self.child], []), {self.root: None})
        _ = self.root.write_text("project")
        _ = self.nested.write_text("feature")
        _ = subprocess.run(["git", "add", "AGENTS.md"], cwd=self.repo, check=True)
        self.assertEqual(
            coverage.target_guides([self.child], []),
            {self.root: b"project", self.nested: b"feature"},
        )
        self.root.unlink()
        with self.assertRaisesRegex(ValueError, "Missing project guide"):
            _ = coverage.target_guides([self.child], [])

    def test_staged_removal_is_not_an_absent_guide(self) -> None:
        _ = subprocess.run(
            ["git", "fast-import", "--quiet"],
            cwd=self.repo,
            check=True,
            input=b"commit refs/heads/fixture\ncommitter Example <> 1000000000 +0000\ndata 4\nseed\nM 100644 inline AGENTS.md\ndata 5\nguide\n\ndone\n",
        )
        _ = subprocess.run(
            ["git", "symbolic-ref", "HEAD", "refs/heads/fixture"],
            cwd=self.repo,
            check=True,
        )
        with self.assertRaisesRegex(ValueError, "Missing project guide"):
            _ = coverage.target_guides([self.repo], [])

    def test_broken_head_is_not_an_unborn_branch(self) -> None:
        _ = self.root.write_text("project")
        head = self.repo / ".git/HEAD"
        ref = self.repo / ".git/refs/heads/invalid"
        _ = head.write_text("ref: refs/heads/invalid\n")
        _ = ref.write_text("broken\n")
        with self.assertRaises(subprocess.CalledProcessError):
            _ = coverage.target_guides([self.repo], [])
        _ = head.write_text("1" * 40 + "\n")
        with self.assertRaises(subprocess.CalledProcessError):
            _ = coverage.target_guides([self.repo], [])

    def test_new_file_and_second_project_do_not_repeat_ancestors(self) -> None:
        _ = self.root.write_text("project")
        _ = self.nested.write_text("feature")
        peer = self.repo / "peer"
        peer.mkdir()
        _ = subprocess.run(["git", "init", "--quiet"], cwd=peer, check=True)
        other = peer / "AGENTS.md"
        _ = other.write_text("second")
        target = self.child / "new.txt"
        self.assertEqual(
            list(coverage.target_guides([self.repo, self.child, peer], [target])),
            [self.root, self.nested, other],
        )
        self.assertEqual(
            list(coverage.target_guides([self.repo], [target])),
            [self.root, self.nested],
        )
        self.assertEqual(list(coverage.target_guides([peer], [])), [other])
        with self.assertRaises(FileNotFoundError):
            _ = coverage.target_guides([target], [])
        target.touch()
        with self.assertRaises(ValueError):
            _ = coverage.target_guides([self.repo], [target])

    def test_no_partial_output_on_missing_or_ambiguous_authority(self) -> None:
        _ = self.root.write_text("valid")
        override_path = self.child / "AGENTS.override.md"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for text in ("", "replacement"):
                _ = override_path.write_text(text)
                with self.assertRaisesRegex(ValueError, "override"):
                    coverage.read_guides([self.repo, self.child], [], index_only=False)
            override_path.unlink()
            _ = self.nested.write_text(" ")
            with self.assertRaisesRegex(ValueError, "Empty"):
                coverage.read_guides([self.child], [], index_only=True)
            self.nested.unlink()
            self.nested.symlink_to(Path(__file__).resolve())
            with self.assertRaisesRegex(ValueError, "within"):
                coverage.read_guides([self.child], [], index_only=True)
            with (
                mock.patch.object(Path, "read_bytes", side_effect=PermissionError),
                self.assertRaises(PermissionError),
            ):
                coverage.read_guides([self.repo], [], index_only=False)
        self.assertEqual(out.getvalue(), "")

    def test_index_reports_a_same_size_change_without_reprinting_the_text(self) -> None:
        _ = self.root.write_text("Only this project")
        _ = self.nested.write_text("first")
        before = io.StringIO()
        with contextlib.redirect_stdout(before):
            coverage.read_guides([self.child], [], index_only=True)
        _ = self.nested.write_text("later")
        after = io.StringIO()
        with contextlib.redirect_stdout(after):
            coverage.read_guides([self.child], [], index_only=True)
        self.assertNotEqual(before.getvalue(), after.getvalue())
        self.assertNotIn("Only this project", after.getvalue())
        full = io.StringIO()
        with contextlib.redirect_stdout(full):
            coverage.read_guides([self.child, self.root], [], index_only=False)
        self.assertEqual(full.getvalue().count("Only this project"), 1)
        self.assertIn("later", full.getvalue())
