"""Runs comment-check.sh, Git's commit-msg hook, on staged changes in scratch repositories."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
HOOK = REPOSITORY / "scripts" / "comment-check.sh"
AGENT_MESSAGE = "Change a thing\n\nAgent-Session: Test\nAgent-Harness: Claude Code\n"
HARNESS_ONLY_MESSAGE = "Change a thing\n\nAgent-Harness: unknown (no session)\n"
HAND_MESSAGE = "Change a thing\n"

REFUSED = {
    "rust line": ("a.rs", "let x = 1;\n// why\n", 2),
    "rust doc": ("a.rs", "fn a() {}\n/// why\nfn b() {}\n", 2),
    "rust inner doc": ("a.rs", "fn a() {}\n//! why\n", 2),
    "rust block": ("a.rs", "fn a() {}\n/* why */\n", 2),
    "javascript line": ("a.js", "const a = 1;\n// why\n", 2),
    "javascript block": ("a.js", "const a = 1;\n/* why */\n", 2),
    "javascript second block line": ("a.js", "const a = 1;\n/*\nwhy\n*/\n", 3),
    "typescript line": ("a.ts", "const a: number = 1;\n// why\n", 2),
    "javascript after regex": ("a.js", "const r = /x/;\n// why\n", 2),
    "swift": ("a.swift", "let a = 1\n// why\n", 2),
    "go": ("a.go", "package main\n// why\n", 2),
    "css": ("a.css", "a { color: red }\n/* why */\n", 2),
    "html": ("a.html", "<p>x</p>\n<!-- why -->\n", 2),
    "html script": ("a.html", "<p>x</p>\n<script>\nlet a = 1;\n// why\n</script>\n", 4),
    "html style": ("a.html", "<p>x</p>\n<style>\na { }\n/* why */\n</style>\n", 4),
    "shell": ("a.sh", "echo hi\n# why\n", 2),
    "shell trailing": ("a.sh", "echo hi # why\n", 1),
    "shell without suffix": ("tool", "#!/bin/sh\necho hi\n# why\n", 3),
    "shell with env shebang": ("tool", "#!/usr/bin/env bash\necho hi\n# why\n", 3),
    "python": ("a.py", "x = 1\n# why\n", 2),
    "python trailing": ("a.py", "x = 1  # why\n", 1),
    "python without suffix": ("tool", "#!/usr/bin/env python3\nx = 1\n# why\n", 3),
    "ruby": ("a.rb", "x = 1\n# why\n", 2),
    "toml": ("a.toml", "a = 1\n# why\n", 2),
    "yaml": ("a.yml", "a: 1\n# why\n", 2),
    "yaml after block scalar": ("a.yml", "a: |\n  text\nb: 1\n# why\n", 4),
    "go directive with a space": ("a.go", "package a\n// go:noinline\n", 2),
    "commented-out export": ("a.js", "let a = 1\n//export const b = 2\n", 2),
    "nix": ("a.nix", "{ }\n# why\n", 2),
    "lua": ("a.lua", "x = 1\n-- why\n", 2),
    "lua block": ("a.lua", "x = 1\n--[[ why ]]\n", 2),
    "sql": ("a.sql", "select 1;\n-- why\n", 2),
    "sql breakpoint prose": ("a.sql", "select 1;\n-- statement-breakpoint\n", 2),
    "sql breakpoint explanation": (
        "a.sql",
        "select 1;\n--> statement-breakpoint because\n",
        2,
    ),
    "sql fake breakpoint": ("a.sql", "select 1;\n-- > statement-breakpoint\n", 2),
    "lua breakpoint": ("a.lua", "x = 1\n--> statement-breakpoint\n", 2),
    "lisp": ("a.el", "(a)\n; why\n", 2),
    "ini": ("a.ini", "[section]\n; why\n", 2),
}

ALLOWED = {
    "shebang alone": ("a.sh", "#!/bin/sh\necho hi\n"),
    "shell usage header": (
        "a.sh",
        "#!/bin/sh\n# Usage: a.sh\n# Does a thing.\necho hi\n",
    ),
    "python usage header": ("a.py", "#!/usr/bin/env python3\n# Usage: a\nx = 1\n"),
    "python docstring": (
        "a.py",
        '"""Usage: a."""\n\n\ndef f():\n    """Does a thing."""\n',
    ),
    "python coding line": ("a.py", "x = 1\n# -*- coding: utf-8 -*-\n"),
    "python type line": ("a.py", "x = []\n# type: list[int]\n"),
    "shellcheck shell": ("a.sh", "echo hi\n# shellcheck shell=bash\n"),
    "go compiler directive": (
        "a.go",
        "package a\n\n//go:noinline\nfunc f() {}\n\n//export g\nfunc g() {}\n",
    ),
    "swiftlint enable": ("a.swift", "let a = 1\n// swiftlint:enable all\n"),
    "rust expect attribute": (
        "a.rs",
        '#[expect(dead_code, reason = "kept")]\nfn a() {}\n',
    ),
    "rust char quote": (
        "a.rs",
        "let quote = '\"';\nlet lifetime: &'static str = \"http://example.com\";\n",
    ),
    "rust raw string": ("a.rs", 'let a = r#"// not # a comment"#;\n'),
    "rust url": ("a.rs", 'let a = "http://example.com";\n'),
    "javascript url": ("a.js", "const a = 'http://example.com';\n"),
    "javascript double slash in string": ("a.js", 'const a = "a // b";\n'),
    "javascript regex": (
        "a.js",
        "const a = /\\/\\//;\nconst b = x.replace(/a\\/\\//g, '');\n",
    ),
    "javascript template": ("a.js", "const a = `http://${host}//x`;\n"),
    "swift url": ("a.swift", 'let a = "http://example.com"\n'),
    "go url": (
        "a.go",
        'package main\nvar a = "http://example.com"\nvar b = `// raw`\n',
    ),
    "go quote rune": (
        "a.go",
        'package main\nvar a, b = \'"\', "http://example.com"\n',
    ),
    "css url": ("a.css", "a { background: url(http://example.com/x.png) }\n"),
    "html link": ("a.html", '<a href="http://example.com">x</a>\n<p>it\'s</p>\n'),
    "shell hash in double quotes": ("a.sh", 'echo "a # b"\n'),
    "shell hash in single quotes": ("a.sh", "echo 'a # b'\n"),
    "shell argument count": ("a.sh", 'echo $# "${#a}" ${a#x} ${a//#/y}\n'),
    "shell escaped hash": ("a.sh", "echo a\\#b\n"),
    "shell url fragment": ("a.sh", "curl http://example.com/#frag\n"),
    "shell heredoc": (
        "a.sh",
        "cat <<EOF\n# data\nEOF\ncat <<'EOF'\n# more data\nEOF\n",
    ),
    "shell indented heredoc": ("a.sh", "cat <<-EOF\n\t# data\n\tEOF\n"),
    "python hash in string": ("a.py", "x = \"a # b\"\ny = 'a # b'\n"),
    "python hash in triple string": ("a.py", "x = '''\n# data\n'''\n"),
    "python url": ("a.py", 'x = "http://example.com"\n'),
    "ruby hash in string": ("a.rb", 'x = "a #{b} # c"\n'),
    "toml hash in string": ("a.toml", "a = \"x # y\"\nb = 'x # y'\n"),
    "yaml url fragment": ("a.yml", "a: http://example.com/#frag\n"),
    "yaml hash in quotes": ("a.yml", 'a: "x # y"\n'),
    "yaml block scalar": (
        "a.yml",
        "steps:\n  - run: |\n      echo hi\n      # data\n  - run: echo\n",
    ),
    "yaml folded scalar": ("a.yml", "a: >-\n  # data\nb: 1\n"),
    "nix string": ("a.nix", "{ a = \"x # y\"; b = ''\n# data\n''; }\n"),
    "lua dashes in string": ("a.lua", 'x = "a -- b"\ny = [[\n-- data\n]]\n'),
    "sql dashes in string": ("a.sql", "select '-- no';\n"),
    "drizzle breakpoint": ("a.sql", "select 1;\n--> statement-breakpoint\nselect 2;\n"),
    "drizzle inline": ("a.sql", "select 1;--> statement-breakpoint\nselect 2;\n"),
    "drizzle indented": ("a.sql", "select 1;\n  --> statement-breakpoint\nselect 2;\n"),
    "drizzle breakpoint crlf": (
        "a.sql",
        "select 1;\r\n--> statement-breakpoint\r\nselect 2;\r\n",
    ),
    "lisp semicolon in string": ("a.el", '(a "x ; y" #\\;)\n'),
    "ini semicolon in value": ("a.ini", "[s]\na = b;c\n"),
    "markdown": ("a.md", "text\n<!-- note -->\n# heading\n"),
    "plain text": ("a.txt", "text\n# note\n// note\n"),
    "vendored path": ("vendor/a.js", "const a = 1;\n// why\n"),
    "node modules": ("node_modules/x/a.js", "const a = 1;\n// why\n"),
    "minified": ("a.min.js", "const a = 1;\n// why\n"),
    "lockfile": ("pnpm-lock.yaml", "a: 1\n# why\n"),
    "generated file": (
        "a.go",
        "// Code generated by tool. DO NOT EDIT.\npackage main\n// why\n",
    ),
    "unknown suffix": ("a.xyz", "a\n# why\n"),
    "json": ("a.json", '{"a": "// b"}\n'),
}

WARNED = {
    "sql suppression": ("a.sql", "select 1;\n-- noqa: LT01\n"),
    "shellcheck disable": ("a.sh", "echo $a\n# shellcheck disable=SC2086\n"),
    "swiftlint disable": ("a.swift", "let a = 1\n// swiftlint:disable all\n"),
    "noqa": ("a.py", "x = 1  # noqa: E501\n"),
    "type ignore": ("a.py", "x = 1  # type: ignore[assignment]\n"),
    "ts ignore": ("a.ts", "const a = 1;\n// @ts-ignore\n"),
    "ts expect error": ("a.ts", "const a = 1;\n// @ts-expect-error\n"),
}


@final
class CommentCheckTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.repository = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.repository),
            "GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=True,
        )

    def stage(self, path: str, content: str) -> None:
        self.stage_each({path: content})

    def stage_each(self, files: dict[str, str]) -> None:
        for path, content in files.items():
            target = self.repository / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        self.git("add", "--", *files)

    def run_hook(self, message: str) -> subprocess.CompletedProcess[str]:
        message_file = self.repository / ".git" / "COMMIT_EDITMSG"
        message_file.write_text(message)
        return subprocess.run(
            [HOOK, message_file],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_every_language_refuses_an_added_comment_and_names_its_file_and_line(
        self,
    ) -> None:
        self.stage_each(
            {f"{name}/{path}": content for name, (path, content, _) in REFUSED.items()}
        )
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1, result.stderr)
        _, _, refused = result.stderr.partition("comments are out")
        for name, (path, _, line) in REFUSED.items():
            with self.subTest(name):
                self.assertIn(f"  {name}/{path}:{line}: ", refused)

    def test_the_refusal_says_comments_are_out_and_where_the_reason_goes(self) -> None:
        self.stage("a.py", "x = 1\n# why\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("comments are out", result.stderr)
        self.assertIn("reason in the commit message", result.stderr)
        self.assertIn("a choice someone might undo gets a test", result.stderr)

    def test_a_commit_with_only_a_harness_trailer_is_still_an_agent_commit(
        self,
    ) -> None:
        self.stage("a.py", "x = 1\n# why\n")
        self.assertEqual(self.run_hook(HARNESS_ONLY_MESSAGE).returncode, 1)

    def test_a_submodule_added_or_updated_beside_a_file_is_passed_over(self) -> None:
        self.git("commit", "--quiet", "--allow-empty", "-m", "base")
        known = self.git("rev-parse", "HEAD").stdout.strip()
        for name, commit in {
            "elsewhere": "1" * 40,
            "in this repository": known,
        }.items():
            with self.subTest(name):
                entry = f"160000,{commit},module"
                self.git("update-index", "--add", "--cacheinfo", entry)
                self.stage("z.py", "x = 1\n")
                result = self.run_hook(AGENT_MESSAGE)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.stage("z.py", "x = 1\n# why\n")
                result = self.run_hook(AGENT_MESSAGE)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("z.py:2", result.stderr)

    def test_every_refused_file_in_one_commit_is_named(self) -> None:
        self.stage("a.py", "x = 1\n# why\n")
        self.stage("b.sh", "echo hi\n# why\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.py:2", result.stderr)
        self.assertIn("b.sh:2", result.stderr)

    def test_only_the_added_lines_are_judged_in_a_file_that_already_has_comments(
        self,
    ) -> None:
        self.stage("a.py", "x = 1\n# old\ny = 2\n")
        self.git("commit", "--quiet", "-m", "base")
        self.stage("a.py", "x = 1\n# old\ny = 3\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)
        self.stage("a.py", "x = 1\n# old\ny = 3\n# new\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.py:4", result.stderr)
        self.assertNotIn("a.py:2", result.stderr)

    def test_every_allowed_form_passes_without_a_warning(self) -> None:
        self.stage_each(
            {f"{name}/{path}": content for name, (path, content) in ALLOWED.items()}
        )
        result = self.run_hook(AGENT_MESSAGE)
        for name, (path, _) in ALLOWED.items():
            with self.subTest(name):
                self.assertNotIn(f"  {name}/{path}:", result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 0)

    def test_a_drizzle_breakpoint_cannot_be_trimmed_to_a_comment(self) -> None:
        self.stage("a.sql", "select 1;\n--> statement-breakpoint\nselect 2;\n")
        self.git("commit", "--quiet", "-m", "base")
        self.stage("a.sql", "select 1;\n-- statement-breakpoint\nselect 2;\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.sql:2", result.stderr)

    def test_a_suppression_directive_passes_with_a_warning(self) -> None:
        self.stage_each(
            {f"{name}/{path}": content for name, (path, content) in WARNED.items()}
        )
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 0, result.stderr)
        _, _, warned = result.stderr.partition("warning")
        for name, (path, _) in WARNED.items():
            with self.subTest(name):
                self.assertIn(f"  {name}/{path}:", warned)

    def test_a_commit_a_person_makes_is_never_checked(self) -> None:
        self.stage("a.py", "x = 1\n# why\n")
        result = self.run_hook(HAND_MESSAGE)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_a_trailer_name_inside_the_message_body_does_not_mark_an_agent(
        self,
    ) -> None:
        self.stage("a.py", "x = 1\n# why\n")
        result = self.run_hook("Mention Agent-Session: in prose\n")
        self.assertEqual(result.returncode, 0)

    def test_a_comment_removed_from_one_file_and_added_to_another_is_a_move(
        self,
    ) -> None:
        self.stage("a.py", "x = 1\n# kept\n")
        self.git("commit", "--quiet", "-m", "base")
        self.stage("a.py", "x = 1\n")
        self.stage("b.py", "y = 2\n# kept\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_renamed_file_keeps_its_comments_and_a_new_comment_in_it_is_refused(
        self,
    ) -> None:
        self.stage("a.py", "x = 1\n# kept\n")
        self.git("commit", "--quiet", "-m", "base")
        self.git("mv", "a.py", "b.py")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)
        self.stage("b.py", "x = 1\n# kept\n# added\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("b.py:3", result.stderr)

    def commit_base(self, path: str, content: str) -> None:
        self.stage(path, content)
        self.git("commit", "--quiet", "-m", "base")

    def start_merge(
        self, ours: dict[str, str], theirs: dict[str, str], *, clean: bool = True
    ) -> None:
        self.commit_base("a.py", "x = 1\n\n\ny = 2\n")
        self.git("switch", "--quiet", "--create", "other")
        self.stage_each(theirs)
        self.git("commit", "--quiet", "-m", "theirs")
        self.git("switch", "--quiet", "-")
        self.stage_each(ours)
        self.git("commit", "--quiet", "-m", "ours")
        merged = subprocess.run(
            ["git", "merge", "--no-commit", "--no-ff", "other"],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(merged.returncode == 0, clean, merged.stdout)

    def test_a_merge_passes_the_comments_the_merged_branch_already_has(self) -> None:
        self.start_merge(
            {"b.py": "z = 3\n"},
            {"a.py": "x = 1\n# theirs\n\n\ny = 2\n", "c.py": "w = 4\n# theirs\n"},
        )
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_a_merge_refuses_a_comment_neither_side_has(self) -> None:
        self.start_merge({"b.py": "z = 3\n"}, {"c.py": "w = 4\n# theirs\n"})
        self.stage("c.py", "w = 4\n# theirs\n# fresh\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("c.py:3", result.stderr)
        self.assertNotIn("c.py:2", result.stderr)

    def test_a_conflict_resolved_by_moving_a_merged_comment_passes(self) -> None:
        self.start_merge(
            {"a.py": "x = 5\n\n\ny = 2\n"},
            {"a.py": "# theirs\nx = 6\n\n\ny = 2\n"},
            clean=False,
        )
        self.stage("a.py", "x = 5\n\n\n# theirs\ny = 2\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_git_merge_itself_commits_a_branch_that_has_comments(self) -> None:
        self.start_merge({"b.py": "z = 3\n"}, {"c.py": "w = 4\n# theirs\n"})
        self.git("merge", "--abort")
        merged = subprocess.run(
            [
                "git",
                "-c",
                "hook.comment-check.event=commit-msg",
                "-c",
                f"hook.comment-check.command={HOOK}",
                "merge",
                "--no-ff",
                "-m",
                AGENT_MESSAGE,
                "other",
            ],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(merged.returncode, 0, merged.stderr)

    def test_a_doc_line_with_a_clause_removed_passes(self) -> None:
        self.commit_base(
            "a.rs", "fn a() {}\n/// Opens the door, because history.\nfn b() {}\n"
        )
        self.stage("a.rs", "fn a() {}\n/// Opens the door.\nfn b() {}\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_trimmed_paragraph_that_re_wraps_passes(self) -> None:
        self.commit_base(
            "a.rs",
            "fn a() {}\n/// Opens the door and\n/// shuts it. This was added in 2019\n/// after a bug report.\nfn b() {}\n",
        )
        self.stage("a.rs", "fn a() {}\n/// Opens the door and shuts it.\nfn b() {}\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_trailing_comment_moved_to_its_own_line_passes(self) -> None:
        self.commit_base("a.py", "x = [1, 2]  # why\n")
        self.stage("a.py", "# why\nx = [\n    1,\n    2,\n]\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_trailing_comment_ruff_leaves_after_a_lone_closing_paren_passes(
        self,
    ) -> None:
        self.commit_base(
            "a.py",
            'EPOCH_STRING_RE = re.compile(r"^[1-3]\\d{9}(\\.\\d+)?$")  # epoch range 2001-2096, like the numeric check\n',
        )
        self.stage(
            "a.py",
            'EPOCH_STRING_RE = re.compile(\n    r"^[1-3]\\d{9}(\\.\\d+)?$"\n)  # epoch range 2001-2096, like the numeric check\n',
        )
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_trimmed_leading_clause_leaves_the_next_word_capitalized_and_passes(
        self,
    ) -> None:
        self.commit_base(
            "a.rs",
            "fn a() {}\n/// Because history, mint this browser's own session.\nfn b() {}\n",
        )
        self.stage(
            "a.rs", "fn a() {}\n/// Mint this browser's own session.\nfn b() {}\n"
        )
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_one_new_word_in_a_trimmed_line_is_refused(self) -> None:
        self.commit_base(
            "a.rs", "fn a() {}\n/// Opens the door, because history.\nfn b() {}\n"
        )
        self.stage("a.rs", "fn a() {}\n/// Opens the big door.\nfn b() {}\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.rs:2", result.stderr)

    def test_a_changed_word_is_refused(self) -> None:
        self.commit_base("a.rs", "fn a() {}\n/// Opens the door.\nfn b() {}\n")
        self.stage("a.rs", "fn a() {}\n/// Opens the gate.\nfn b() {}\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 1)

    def test_reordered_words_are_refused(self) -> None:
        self.commit_base("a.rs", "fn a() {}\n/// Opens the door.\nfn b() {}\n")
        self.stage("a.rs", "fn a() {}\n/// The door opens.\nfn b() {}\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 1)

    def test_a_removed_word_cannot_be_used_twice(self) -> None:
        self.commit_base("a.rs", "fn a() {}\n/// Opens the door.\nfn b() {}\n")
        self.stage(
            "a.rs",
            "fn a() {}\n/// Opens the door.\n/// Opens the door.\nfn b() {}\n",
        )
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 1)

    def test_a_new_comment_in_a_hunk_that_removes_an_unrelated_comment_is_refused(
        self,
    ) -> None:
        self.commit_base("a.py", "x = 1\n# old reason\ny = 2\n")
        self.stage("a.py", "x = 1\n# fresh note\ny = 2\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.py:2", result.stderr)

    def test_a_removed_comment_passes(self) -> None:
        self.stage("a.py", "x = 1\n# old\n")
        self.git("commit", "--quiet", "-m", "base")
        self.stage("a.py", "x = 1\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_deleted_file_passes(self) -> None:
        self.stage("a.py", "x = 1\n# old\n")
        self.git("commit", "--quiet", "-m", "base")
        self.git("rm", "--quiet", "a.py")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_file_marked_generated_in_gitattributes_passes(self) -> None:
        self.stage(".gitattributes", "a.py linguist-generated\n")
        self.stage("a.py", "x = 1\n# why\n")
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_a_file_with_a_comment_and_a_space_in_its_path_is_named(self) -> None:
        self.stage("my dir/a b.py", "x = 1\n# why\n")
        result = self.run_hook(AGENT_MESSAGE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("my dir/a b.py:2", result.stderr)

    def test_a_commit_with_nothing_staged_passes(self) -> None:
        self.assertEqual(self.run_hook(AGENT_MESSAGE).returncode, 0)

    def test_git_runs_the_hook_on_a_real_agent_commit_and_leaves_a_hand_commit_alone(
        self,
    ) -> None:
        hook_options = (
            "-c",
            "hook.comment-check.event=commit-msg",
            "-c",
            f"hook.comment-check.command={HOOK}",
        )
        self.stage("a.py", "x = 1\n# why\n")
        agent = subprocess.run(
            ["git", *hook_options, "commit", "-m", "Change", "-m", "Agent-Session: T"],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(agent.returncode, 0)
        self.assertIn("comments are out", agent.stderr)
        hand = subprocess.run(
            ["git", *hook_options, "commit", "-m", "Change"],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(hand.returncode, 0, hand.stderr)

    def test_the_hook_is_wired_into_gitconfig(self) -> None:
        configured = subprocess.run(
            [
                "git",
                "config",
                "--file",
                REPOSITORY / ".gitconfig",
                "--get-regexp",
                r"^hook\.comment-check\.",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("hook.comment-check.event commit-msg", configured)
        self.assertIn("scripts/comment-check.sh", configured)


if __name__ == "__main__":
    unittest.main()
