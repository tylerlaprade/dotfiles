import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
lazy from collections.abc import Mapping

HOOKS = Path(__file__).resolve().parents[1] / ".claude/hooks"


class MuseManifestInputTest(unittest.TestCase):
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

    def additions(self, tool: str, fields: dict[str, object]) -> list[str]:
        before = '{"name":"fixture","dependencies":{"existing":"1"}}'
        result = subprocess.run(
            [
                "jq",
                "-r",
                "-L",
                str(HOOKS),
                "--arg",
                "before",
                before,
                r'include "dependencies"; . as $input | edited_manifests | split("\t") as $path | $input | added_by_edit($path[0]; $before; $path[1])',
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
            check=True,
        )
        return result.stdout.splitlines()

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


if __name__ == "__main__":
    unittest.main()
