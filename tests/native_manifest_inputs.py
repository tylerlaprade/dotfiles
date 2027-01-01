import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
lazy from collections.abc import Mapping

HOOKS = Path(__file__).resolve().parents[1] / ".claude/hooks"


class NativeManifestInputTest(unittest.TestCase):
    def shell_policy(self, event: Mapping[str, object], command: str) -> str:
        result = subprocess.run(
            [
                "/bin/bash",
                "-c",
                'source "$1"; hook_harness=muse; cwd_of_event "$2"; ' + command,
                "bash",
                str(HOOKS / "command-rules.sh"),
                json.dumps(event),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        return result.stdout

    def shell_directory(self, event: Mapping[str, object]) -> str:
        return self.shell_policy(event, 'printf "%s" "$event_cwd"')

    def additions(
        self,
        tool: str,
        fields: dict[str, object],
        before: str = '{"name":"fixture","dependencies":{"existing":"1"}}',
        original: str | None = None,
    ) -> list[str]:
        result = self.read_edit(tool, fields, before, original)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def read_edit(
        self,
        tool: str,
        fields: dict[str, object],
        before: str = '{"name":"fixture","dependencies":{"existing":"1"}}',
        original: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "jq",
                "-r",
                "-L",
                str(HOOKS),
                "--arg",
                "before",
                before,
                "--arg",
                "original",
                before if original is None else original,
                r'include "dependencies"; . as $input | edited_manifests | split("\t") as [$path, $kind, $source] | $input | added_by_edit($path; $before; $kind; $source; $original)',
            ],
            input=json.dumps(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "native-muse-session",
                    "tool_name": tool,
                    "tool_input": fields,
                }
            ),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_shell_policy_uses_effective_tool_workdir_before_workspace_cwd(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            actual = workspace / "actual-tool-directory"
            actual.mkdir()
            self.assertEqual(
                self.shell_directory(
                    {"cwd": str(workspace), "tool_input": {"workdir": str(actual)}}
                ),
                str(actual),
            )

    def test_relative_workdir_resolves_and_parent_manifest_walk_terminates(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            (workspace / "subdir").mkdir()
            (workspace / "package.json").write_text(
                '{"dependencies":{"native-fixture-dependency":"1"}}',
            )
            event = {"cwd": str(workspace), "tool_input": {"workdir": "subdir"}}
            self.assertEqual(self.shell_directory(event), str(workspace / "subdir"))
            self.assertEqual(
                self.shell_policy(
                    event,
                    'already_listed "npm install" native-fixture-dependency || exit 1; '
                    "if runs_installed npx native-fixture-uninstalled-command; then exit 1; fi; printf checked",
                ),
                "checked",
            )

    def test_json_escaped_workdir_and_workspace_decode_without_fallback(self) -> None:
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve() / 'workspace "quoted" \\ 🐚'
            actual = workspace / 'subdir "quoted" \\ 🐚'
            actual.mkdir(parents=True)
            for workdir in [actual.name, str(actual)]:
                with self.subTest(workdir=workdir):
                    self.assertEqual(
                        self.shell_directory(
                            {"cwd": str(workspace), "tool_input": {"workdir": workdir}}
                        ),
                        str(actual),
                    )
            self.assertEqual(
                self.shell_directory({"cwd": str(workspace)}), str(workspace)
            )

    def test_workspace_alias_and_absent_workdir_use_actual_workspace(self) -> None:
        with TemporaryDirectory() as directory:
            workspace = str(Path(directory).resolve())
            for event in [
                {"cwd": workspace},
                {"workspaceRoot": workspace},
                {"cwd": workspace, "tool_input": {"workdir": "/workspace"}},
            ]:
                with self.subTest(event=event):
                    self.assertEqual(self.shell_directory(event), workspace)
            self.assertEqual(self.shell_directory({}), str(Path.cwd()))

    def test_empty_invalid_missing_and_unverified_alias_paths_deny_clearly(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            workspace = str(Path(directory).resolve())
            for workdir in ["", None, 3, "missing", "/workspace/subdir", "line\nbreak"]:
                with self.subTest(workdir=workdir):
                    output = self.shell_directory(
                        {"cwd": workspace, "tool_input": {"workdir": workdir}}
                    )
                    decision = cast("dict[str, dict[str, str]]", json.loads(output))[
                        "hookSpecificOutput"
                    ]
                    self.assertEqual(decision["permissionDecision"], "deny")
                    self.assertNotEqual(decision["permissionDecisionReason"], "")

    def test_native_muse_find_replace_detects_added_dependency(self) -> None:
        self.assertEqual(
            self.additions(
                "edit_file",
                {
                    "path": "package.json",
                    "find": '"existing":"1"',
                    "replace": '"existing":"1","new-dependency":"2"',
                },
            ),
            ["new-dependency"],
        )

    def test_native_muse_version_edit_and_ordinary_file_do_not_add_dependencies(
        self,
    ) -> None:
        self.assertEqual(
            self.additions(
                "edit_file",
                {
                    "path": "package.json",
                    "find": '"existing":"1"',
                    "replace": '"existing":"2"',
                },
            ),
            [],
        )
        self.assertEqual(
            self.additions(
                "edit_file", {"path": "README.md", "find": "one", "replace": "two"}
            ),
            [],
        )

    def test_native_muse_write_file_uses_actual_path_and_content(self) -> None:
        self.assertEqual(
            self.additions(
                "write_file",
                {
                    "path": "package.json",
                    "content": '{"dependencies":{"new-dependency":"2"}}',
                },
            ),
            ["new-dependency"],
        )

    def test_native_muse_edit_list_detects_an_addition_in_any_edit(self) -> None:
        self.assertEqual(
            self.additions(
                "edit_file",
                {
                    "path": "package.json",
                    "edits": [
                        {"find": '"fixture"', "replace": '"renamed"'},
                        {
                            "find": '"existing":"1"',
                            "replace": '"existing":"1","new-dependency":"2"',
                        },
                    ],
                },
            ),
            ["new-dependency"],
        )

    def test_native_antigravity_single_and_listed_edits_detect_additions(self) -> None:
        single: dict[str, object] = {
            "Target": '"existing":"1"',
            "Replacement": '"existing":"1","new-dependency":"2"',
        }
        self.assertEqual(
            self.additions("edit_file", {"Path": "package.json", **single}),
            ["new-dependency"],
        )
        self.assertEqual(
            self.additions(
                "edit_file",
                {
                    "Path": "package.json",
                    "Edits": [
                        {"Target": '"fixture"', "Replacement": '"renamed"'},
                        single,
                    ],
                },
            ),
            ["new-dependency"],
        )

    def test_native_antigravity_version_edit_and_ordinary_file_add_nothing(
        self,
    ) -> None:
        bump = {"Target": '"existing":"1"', "Replacement": '"existing":"2"'}
        self.assertEqual(
            self.additions("edit_file", {"Path": "package.json", **bump}), []
        )
        self.assertEqual(
            self.additions("edit_file", {"Path": "package.json", "Edits": [bump]}), []
        )
        self.assertEqual(
            self.additions("write_file", {"Path": "README.md", "Content": "text"}), []
        )

    def test_native_antigravity_write_file_uses_its_path_and_content(self) -> None:
        self.assertEqual(
            self.additions(
                "write_file",
                {
                    "Path": "package.json",
                    "Content": '{"dependencies":{"new-dependency":"2"}}',
                    "Overwrite": True,
                },
            ),
            ["new-dependency"],
        )

    def test_native_opencode_edit_write_and_patch_detect_additions(self) -> None:
        after = (
            '{"name":"fixture","dependencies":{"existing":"1","new-dependency":"2"}}'
        )
        calls: list[tuple[str, dict[str, object]]] = [
            (
                "edit",
                {
                    "path": "package.json",
                    "oldString": '"existing":"1"',
                    "newString": '"existing":"1","new-dependency":"2"',
                },
            ),
            ("write", {"path": "package.json", "content": after}),
            (
                "patch",
                {
                    "patchText": "*** Begin Patch\n*** Update File: package.json\n@@\n"
                    '-{"name":"fixture","dependencies":{"existing":"1"}}\n'
                    f"+{after}\n*** End Patch"
                },
            ),
        ]
        for tool, fields in calls:
            with self.subTest(tool=tool):
                self.assertEqual(self.additions(tool, fields), ["new-dependency"])

    def test_native_opencode_replace_all_reaches_every_match(self) -> None:
        before = '{"dependencies":{"one":"1"},"devDependencies":{"one":"1"}}'
        fields: dict[str, object] = {
            "path": "package.json",
            "oldString": '"one":"1"}}',
            "newString": '"one":"1","two":"1"}}',
        }
        self.assertEqual(self.additions("edit", fields, before), ["two"])
        everywhere: dict[str, object] = {
            "path": "package.json",
            "oldString": "one",
            "newString": "two",
            "replaceAll": True,
        }
        self.assertEqual(self.additions("edit", everywhere, before), ["two"])

    def test_a_patch_that_moves_a_file_onto_a_manifest_counts_its_additions(
        self,
    ) -> None:
        text = '{"dependencies":{"existing":"1","new-dependency":"2"}}'
        for header in ["*** Move to: package.json", "  *** Move to: package.json  "]:
            with self.subTest(header=header):
                self.assertEqual(
                    self.additions(
                        "patch",
                        {
                            "patchText": "*** Begin Patch\n*** Update File: draft.json\n"
                            f"{header}\n@@\n-{{}}\n+{text}\n*** End Patch"
                        },
                        original="{}",
                    ),
                    ["new-dependency"],
                )

    def test_moving_a_manifest_carries_the_dependencies_it_had(self) -> None:
        text = '{"dependencies":{"carried":"1"}}'
        move = (
            "*** Begin Patch\n*** Update File: old/package.json\n"
            "*** Move to: new/package.json\n"
        )
        changes: list[tuple[str, list[str]]] = [
            (f"@@\n {text}\n", []),
            (
                f'@@\n-{text}\n+{{"dependencies":{{"carried":"1","fresh":"1"}}}}\n',
                ["fresh"],
            ),
        ]
        for change, added in changes:
            with self.subTest(change=change):
                self.assertEqual(
                    self.additions(
                        "apply_patch",
                        {"command": f"{move}{change}*** End Patch"},
                        before="",
                        original=text,
                    ),
                    added,
                )

    def test_moving_onto_the_approval_file_is_an_edit_of_it(self) -> None:
        patch = (
            "*** Begin Patch\n*** Update File: notes.txt\n"
            "*** Move to: install-approvals.jsonl\n@@\n-a\n+b\n*** End Patch"
        )
        found = subprocess.run(
            [
                "jq",
                "-r",
                "-L",
                str(HOOKS),
                'include "dependencies"; edited_manifests',
            ],
            input=json.dumps({"tool_input": {"command": patch}}),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(
            found.stdout, "install-approvals.jsonl\tapprovals\tnotes.txt\n"
        )

    def test_an_edit_the_check_cannot_follow_is_an_error(self) -> None:
        unknown: dict[str, dict[str, object]] = {
            "no path": {"filename": "package.json", "content": "{}"},
            "anchored lines": {
                "file_path": "package.json",
                "edits": [{"op": "replace", "anchor": "1:a", "content": "x"}],
            },
            "one unknown step": {
                "path": "package.json",
                "edits": [{"find": '"existing"', "replace": '"other"'}, {"insert": 1}],
            },
            "steps that are not a list": {"path": "package.json", "edits": "[]"},
            "text not in the file": {
                "path": "package.json",
                "find": "absent",
                "replace": "new",
            },
            "a patch that does not match": {
                "command": "*** Update File: package.json\n@@\n-absent\n+new"
            },
        }
        for name, fields in unknown.items():
            with self.subTest(name):
                self.assertNotEqual(self.read_edit("edit", fields).returncode, 0)


if __name__ == "__main__":
    unittest.main()
