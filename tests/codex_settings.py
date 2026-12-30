# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import cast, final, override

from tests.lib.settings_mac import SettingsHome

REPOSITORY = Path(__file__).resolve().parents[1]
SYNC = "scripts/sync/sync-codex-settings.py"
CARRIED = "scripts/setup/codex-settings.json"
PROJECT_FILES = ("AGENTS.override.md", "AGENTS.md")

type Setting = bool | int | str | list[str] | dict[str, Setting]
type Settings = dict[str, Setting]

FAKE_CODEX = f"""#!{sys.executable}
import hashlib, json, os, sys, tomllib
from pathlib import Path

config = Path(os.environ["HOME"]) / ".codex/config.toml"

def version():
    return hashlib.sha256(config.read_bytes() if config.exists() else b"").hexdigest()

def segments(key_path):
    table = tomllib.loads(key_path + " = 0")
    names = []
    while table != 0:
        [(name, table)] = table.items()
        names.append(name)
    return names

def lines(table, parents=()):
    for name, value in table.items():
        path = (*parents, name)
        if isinstance(value, dict) and value:
            yield from lines(value, path)
        else:
            yield ".".join(json.dumps(part) for part in path) + " = " + ("{{}}" if value == {{}} else json.dumps(value))

def write(params):
    with (Path(os.environ["HOME"]) / "writes").open("a") as writes:
        writes.write(json.dumps(params) + "\\n")
    if params["expectedVersion"] != version():
        return "configVersionConflict"
    settings = tomllib.loads(config.read_text()) if config.exists() else {{}}
    for edit in params["edits"]:
        if edit["keyPath"] in os.environ.get("REFUSED", "").split():
            return "Invalid configuration: " + edit["keyPath"]
        *parents, last = segments(edit["keyPath"])
        table = settings
        for name in parents:
            table = table.setdefault(name, {{}})
        if edit["value"] is None:
            table.pop(last, None)
        else:
            table[last] = edit["value"]
    for name, server in settings.get("mcp_servers", {{}}).items():
        if not server.keys() & {{"command", "url"}}:
            return "invalid transport in mcp_servers." + name
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("\\n".join(lines(settings)) + "\\n")

for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    reply = {{"id": message["id"], "result": {{}}}}
    if message["method"] == "config/read":
        reply["result"] = {{"layers": [{{"name": {{"type": "user"}}, "version": version()}}]}}
        if "CODEX_WRITES" in os.environ:
            with config.open("a") as settings:
                settings.write(os.environ["CODEX_WRITES"] + "\\n")
    elif message["method"] == "config/batchWrite":
        refusal = write(message["params"])
        if refusal is not None:
            reply = {{"id": message["id"], "error": {{"message": refusal}}}}
    elif message["method"] != "initialize":
        sys.exit("unexpected " + message["method"])
    print(json.dumps(reply), flush=True)
"""

KEY = "sk-proj-abcdefghijklmnop"
OPAQUE = "9f8e7d6c5b4a39281706f5e4d3c2b1a0"
APP_BROWSER: Settings = {
    "command": "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl",
    "args": [],
    "startup_timeout_sec": 120,
    "env": {"BROWSER_USE_CODEX_APP_VERSION": "26.1215"},
}
APP_MARKETPLACES: Settings = {
    "openai-bundled": {
        "source_type": "local",
        "source": "/Users/tyler/.codex/.tmp/bundled-marketplaces/openai-bundled",
    },
    "openai-primary-runtime": {
        "source_type": "local",
        "source": "/Users/tyler/.cache/codex-runtimes/codex-primary-runtime/plugins/openai-primary-runtime",
    },
}
APP_NOTIFY = [
    "/Users/tyler/.codex/computer-use/Codex Computer Use.app/Contents/MacOS/Client",
    "turn-ended",
]
WRITTEN_BY_THE_MACHINE: Settings = {
    "notify": cast("Setting", APP_NOTIFY),
    "projects": {"/Users/tyler/Code/app": {"trust_level": "trusted"}},
    "hooks": {
        "state": {"github@openai-curated:hooks.json:0": {"trusted_hash": "sha256:1"}}
    },
    "marketplaces": APP_MARKETPLACES,
    "mcp_servers": {"node_repl": APP_BROWSER},
    "plugins": {"browser@openai-bundled": {"enabled": True}},
    "notice": {
        "model_migrations": {"gpt-5.3-codex": "gpt-5.4"},
        "external_config_migration_prompts": {"home_last_prompted_at": 1779332708},
    },
    "tui": {
        "model_availability_nux": {"gpt-6-astra": 4},
        "recap_2026_seen": True,
        "screen_reader_detection_done": True,
    },
    "audio": {"microphone": "Desk microphone"},
    "desktop": {
        "audioOutputDeviceId": "speakers",
        "open-in-target-preferences": {"perPath": {"/Users/tyler/Code/app": "zed"}},
    },
}
SECRETS: Settings = {
    "shell_environment_policy": {"set": {"DEPLOY": "hunter2"}},
    "experimental_bearer_token": "hunter2",
    "otel": {"exporter": {"otlp-http": {"headers": {"x-team": "hunter2"}}}},
    "model_providers": {
        "proxy": {
            "http_headers": {"x-team": "hunter2"},
            "base_url": "https://tyler:hunter2@proxy.example.com",
        }
    },
    "mcp_servers": {
        "deploy": {
            "command": "deploy-mcp",
            "args": ["--api-key", "hunter2"],
            "env": {"DEPLOY": "hunter2"},
        },
        "hosted": {"url": f"https://mcp.example.com/s/{OPAQUE}/mcp"},
        "search": {"url": "https://mcp.example.com/?token=hunter2"},
    },
    "developer_instructions": f"Use {KEY} to sign in",
}
NAMED_LIKE_SECRETS: Settings = {
    "model_auto_compact_token_limit": 900000,
    "mcp_oauth_credentials_store": "keyring",
    "tui": {"status_line": ["task-progress", "used-tokens", "model-with-reasoning"]},
    "mcp_servers": {
        "docs": {
            "url": "https://developers.example.com/mcp",
            "bearer_token_env_var": "DOCS_TOKEN",
        }
    },
}


def toml_lines(table: Settings, parents: tuple[str, ...] = ()) -> list[str]:
    lines: list[str] = []
    for name, value in table.items():
        path = (*parents, name)
        if isinstance(value, dict):
            lines += toml_lines(value, path)
        else:
            lines.append(
                ".".join(json.dumps(part) for part in path) + f" = {json.dumps(value)}"
            )
    return lines


def joined(first: Settings, second: Settings) -> Settings:
    result = dict(first)
    for name, value in second.items():
        existing = result.get(name)
        result[name] = (
            joined(existing, value)
            if isinstance(existing, dict) and isinstance(value, dict)
            else value
        )
    return result


@final
class Mac:
    def __init__(self, root: Path, host_name: str, role: str) -> None:
        self.repo = root / host_name / "repo"
        self.home = root / host_name / "home"
        self.fakes = root / host_name / "fakes"
        self.written = root / host_name / "written"
        for folder in (
            self.home / ".codex",
            self.fakes,
            self.repo / "scripts/sync",
            self.repo / "scripts/bin",
            self.repo / "scripts/setup",
        ):
            folder.mkdir(parents=True)
        for script in REPOSITORY.glob("scripts/sync/*.py"):
            _ = shutil.copy(script, self.repo / "scripts/sync" / script.name)
        _ = shutil.copy(
            REPOSITORY / "scripts/bin/machine-role.sh",
            self.repo / "scripts/bin/machine-role.sh",
        )
        _ = (self.repo / "scripts/setup/machines.conf").write_text(
            f"{host_name} {role}\n"
        )
        for name, body in (
            ("codex", FAKE_CODEX),
            ("scutil", f"#!/bin/bash\necho {host_name}\n"),
        ):
            _ = (self.fakes / name).write_text(body)
            (self.fakes / name).chmod(0o755)
        self.config = self.home / ".codex/config.toml"
        self.shared_file = self.repo / "scripts/setup/codex-settings.json"
        self.state = self.home / ".local/state/dotfiles-sync"

    def run_sync(self, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.repo / SYNC)],
            capture_output=True,
            text=True,
            check=False,
            env={
                "PATH": f"{self.fakes}:/usr/bin:/bin",
                "HOME": str(self.home),
                "PYTHONDONTWRITEBYTECODE": "1",
                "DOTFILES_SYNC_WRITTEN": str(self.written),
                **environment,
            },
        )

    def sync(self) -> None:
        result = self.run_sync()
        if result.returncode != 0:
            raise AssertionError(result.stderr)

    def set_live(self, settings: Settings) -> None:
        _ = self.config.write_text("\n".join(toml_lines(settings)) + "\n")

    def live(self) -> Settings:
        return cast("Settings", tomllib.loads(self.config.read_text()))

    def change(self, changes: Settings) -> None:
        self.set_live(joined(self.live(), changes))

    def shared(self) -> Settings:
        return cast("Settings", json.loads(self.shared_file.read_text()))

    def pull_from(self, other: Mac) -> None:
        _ = shutil.copy(other.shared_file, self.shared_file)

    def log(self) -> str:
        return (self.home / "Library/Logs/dotfiles-sync.log").read_text()


class CodexSettingsTest(SettingsHome):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.laptop: Mac = Mac(root, "Laptop", "personal")
        self.host: Mac = Mac(root, "Host", "agent")
        self.runner: Mac = Mac(root, "Runner", "agent ci")

    def both_start_with(self, settings: Settings) -> None:
        self.laptop.set_live(settings)
        self.host.set_live(settings)
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()

    def send(self, source: Mac, target: Mac) -> None:
        source.sync()
        target.pull_from(source)
        target.sync()


def instruction_folders(repo: Path) -> set[Path]:
    if not (repo / ".git").exists():
        return {file.parent for name in PROJECT_FILES for file in repo.rglob(name)}
    nested = [f"*/{name}" for name in PROJECT_FILES]
    files = subprocess.run(
        ["git", "ls-files", "-z", "--", *PROJECT_FILES, *nested],
        cwd=repo,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return {(repo / file).parent for file in files.split("\0") if file != ""}


def project_bytes(repo: Path, folder: Path) -> int:
    total = 0
    for directory in (folder, *folder.parents):
        for name in PROJECT_FILES:
            file = directory / name
            if file.is_file() and (size := file.stat().st_size) > 0:
                total += size
                break
        if directory == repo:
            return total
    raise ValueError(f"{folder} is outside {repo}")


@final
class CarriedTest(CodexSettingsTest):
    def test_worker_profile_limits_access_and_excludes_personal_preferences(
        self,
    ) -> None:
        profile = REPOSITORY / "scripts/setup/codex-worker.config.toml"
        settings = cast("Settings", tomllib.loads(profile.read_text()))
        self.assertEqual(settings["approval_policy"], "on-request")
        self.assertEqual(settings["approvals_reviewer"], "auto_review")
        self.assertEqual(settings["sandbox_mode"], "workspace-write")
        sandbox = cast("Settings", settings.get("sandbox_workspace_write", {}))
        self.assertFalse(sandbox.get("network_access", False))
        self.assertEqual(sandbox.get("writable_roots", []), [])
        self.assertNotIn("tui", settings)

    def test_worker_policy_only_overrides_the_default_for_an_active_exception(
        self,
    ) -> None:
        setup = self.host.repo / "scripts/setup"
        deadline = setup / "codex-worker-until"
        _ = deadline.write_text("4102444800")
        layer = setup / "codex-worker.config.toml"
        prefix = "Default\n\n## Worker additions\n"

        def set_policy(value: str) -> None:
            _ = layer.write_text(f"[auto_review]\npolicy = {json.dumps(value)}\n")

        base: Settings = {"approval_policy": "never", "approvals_reviewer": "user"}
        self.host.set_live(base)
        set_policy(prefix)
        self.host.sync()
        self.assertEqual(self.host.live(), base)
        set_policy(prefix + "Local limit")
        self.host.sync()
        self.assertEqual(
            self.host.live(),
            base | {"auto_review": {"policy": prefix + "Local limit"}},
        )
        self.assertNotIn("auto_review.policy", self.host.shared())
        self.host.sync()
        self.assertNotIn("auto_review.policy", self.host.shared())
        _ = deadline.write_text("1")
        self.host.sync()
        self.assertEqual(self.host.live(), base)
        self.host.change({"auto_review": {"policy": "Personal"}})
        _ = deadline.write_text("4102444800")
        self.host.sync()
        self.assertEqual(self.host.live()["auto_review"], {"policy": "Personal"})

    def test_project_instructions_fit_in_every_checkout(self) -> None:
        carried = cast("Settings", json.loads((REPOSITORY / CARRIED).read_text()))
        limit = carried.get("project_doc_max_bytes", 32 * 1024)
        if type(limit) is not int:
            self.fail("project_doc_max_bytes must be an integer")
        repos = {git.parent for git in REPOSITORY.parent.glob("*/.git") if git.is_dir()}
        for repo in sorted(repos | {REPOSITORY}):
            for folder in sorted(instruction_folders(repo)):
                with self.subTest(folder=folder):
                    self.assertLessEqual(
                        project_bytes(repo, folder),
                        limit,
                        "Codex cuts off project instructions",
                    )

    def test_a_nested_override_replaces_only_its_own_folder_in_bytes(self) -> None:
        repo = self.host.repo
        child = repo / "scripts"
        _ = (repo / "AGENTS.md").write_bytes(b"root")
        _ = (child / "AGENTS.md").write_bytes(b"overridden")
        _ = (child / "AGENTS.override.md").write_bytes("é".encode())
        self.assertEqual(instruction_folders(repo), {repo, child})
        self.assertEqual(project_bytes(repo, child), 6)

    def test_no_model_is_named_so_codex_uses_its_newest(self) -> None:
        carried = cast("Settings", json.loads((REPOSITORY / CARRIED).read_text()))
        self.assertNotIn("model", carried)

    def test_a_model_picked_on_one_mac_stays_there_while_its_effort_travels(
        self,
    ) -> None:
        self.both_start_with({"model_reasoning_effort": "high"})
        self.laptop.change({"model": "gpt-picked", "model_reasoning_effort": "xhigh"})
        self.send(self.laptop, self.host)
        self.assertEqual(self.laptop.live()["model"], "gpt-picked")
        self.assertNotIn("model", self.laptop.shared())
        self.assertNotIn("model", self.host.live())
        self.assertEqual(self.host.live()["model_reasoning_effort"], "xhigh")

    def test_an_unnamed_setting_survives_disappearance_on_the_other_mac(
        self,
    ) -> None:
        self.both_start_with({"review_model": "gpt-6.3-astra"})
        self.laptop.change({"brand_new": {"setting": ["a", "b"]}, "another": 3})
        self.send(self.laptop, self.host)
        self.assertEqual(
            self.host.live(),
            {
                "review_model": "gpt-6.3-astra",
                "brand_new": {"setting": ["a", "b"]},
                "another": 3,
            },
        )
        self.host.set_live({"review_model": "gpt-6.3-astra"})
        self.send(self.host, self.laptop)
        self.assertEqual(self.laptop.live()["brand_new"], {"setting": ["a", "b"]})
        self.assertEqual(self.laptop.live()["another"], 3)

    def test_names_that_need_quotes_arrive_as_they_were(self) -> None:
        self.both_start_with({"review_model": "gpt-6.3-astra"})
        odd: Settings = {"tools": {'a.b "c" \\ d@e/f': {"on": True}}}
        self.laptop.change(odd)
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live()["tools"], odd["tools"])

    def test_settings_only_named_like_secrets_are_carried(self) -> None:
        self.both_start_with({"review_model": "gpt-6.3-astra"})
        self.laptop.change(NAMED_LIKE_SECRETS)
        self.send(self.laptop, self.host)
        self.assertEqual(
            self.host.live(), {"review_model": "gpt-6.3-astra", **NAMED_LIKE_SECRETS}
        )

    def test_a_setting_that_becomes_a_table_replaces_the_old_one(self) -> None:
        self.both_start_with({"approval_policy": "never"})
        granular: Settings = {"approval_policy": {"granular": {"rules": True}}}
        self.laptop.set_live(granular)
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live(), granular)
        self.laptop.set_live({"approval_policy": "never"})
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live()["approval_policy"], "never")

    def test_a_server_removed_on_one_mac_goes_from_the_other_with_its_key(self) -> None:
        servers: Settings = {
            "mcp_servers": {
                "deploy": {"command": "deploy-mcp", "env": {"DEPLOY": "hunter2"}},
                "docs": {"url": "https://developers.example.com/mcp"},
            }
        }
        self.both_start_with(servers)
        self.laptop.set_live(
            {"mcp_servers": {"docs": {"url": "https://developers.example.com/mcp"}}}
        )
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live(), self.laptop.live())


@final
class StaysTest(CodexSettingsTest):
    def test_what_the_machine_writes_changes_nothing_in_the_repo(self) -> None:
        self.both_start_with(
            {"review_model": "gpt-6.3-astra", "tui": {"theme": "dracula"}}
        )
        before = self.laptop.shared_file.read_bytes()
        self.laptop.written.unlink()
        self.laptop.change(WRITTEN_BY_THE_MACHINE)
        live = self.laptop.config.read_bytes()
        self.laptop.sync()
        self.assertEqual(self.laptop.shared_file.read_bytes(), before)
        self.assertNotIn(str(self.laptop.shared_file), self.laptop.written.read_text())
        self.assertEqual(self.laptop.config.read_bytes(), live)

    def test_no_secret_reaches_the_repo_or_the_log(self) -> None:
        self.laptop.set_live(SECRETS)
        self.laptop.sync()
        shared = self.laptop.shared_file.read_text()
        for secret in ("hunter2", KEY, OPAQUE):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, shared)
        self.assertEqual(
            self.laptop.shared(), {"mcp_servers.deploy.command": "deploy-mcp"}
        )

    def test_a_server_keeps_each_macs_own_key(self) -> None:
        self.both_start_with({"mcp_servers": {"deploy": {"command": "deploy-mcp"}}})
        self.laptop.change({"mcp_servers": {"deploy": {"env": {"DEPLOY": "hunter2"}}}})
        self.host.change({"mcp_servers": {"deploy": {"env": {"DEPLOY": "other"}}}})
        self.laptop.change({"mcp_servers": {"deploy": {"command": "deploy-mcp-2"}}})
        self.send(self.laptop, self.host)
        self.assertEqual(
            self.host.live(),
            {
                "mcp_servers": {
                    "deploy": {"command": "deploy-mcp-2", "env": {"DEPLOY": "other"}}
                }
            },
        )

    def test_a_plugin_an_app_turned_on_carries_once_someone_turns_it_off(self) -> None:
        bundled: Settings = {
            "marketplaces": APP_MARKETPLACES,
            "plugins": {
                "plan@openai-bundled": {"enabled": True},
                "github@openai-curated": {"enabled": True},
            },
        }
        self.laptop.set_live(bundled)
        self.host.set_live(
            {
                "marketplaces": APP_MARKETPLACES,
                "plugins": {"plan@openai-bundled": {"enabled": True}},
            }
        )
        self.send(self.laptop, self.host)
        self.assertEqual(
            self.host.shared(), {'plugins."github@openai-curated".enabled': True}
        )
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.laptop.change(
                    {"plugins": {"plan@openai-bundled": {"enabled": enabled}}}
                )
                self.send(self.laptop, self.host)
                plugins = cast("dict[str, Settings]", self.host.live()["plugins"])
                self.assertEqual(plugins["plan@openai-bundled"], {"enabled": enabled})

    def test_an_app_taking_over_a_setting_does_not_remove_it_elsewhere(self) -> None:
        chosen: Settings = {"notify": ["/Users/tyler/Code/dotfiles/notify"]}
        self.both_start_with(chosen)
        self.laptop.set_live({"notify": cast("Setting", APP_NOTIFY)})
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live(), chosen)
        self.laptop.set_live({"notify": ["/Users/tyler/Code/dotfiles/notify-2"]})
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live(), self.laptop.live())


@final
class ConflictTest(CodexSettingsTest):
    def test_the_change_synced_later_wins_on_both_macs_and_is_logged_where_it_lands(
        self,
    ) -> None:
        self.both_start_with({"model_reasoning_effort": "medium", "personality": "a"})
        self.laptop.change({"model_reasoning_effort": "xhigh", "personality": "b"})
        self.host.change({"model_reasoning_effort": "high"})
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        for mac in (self.laptop, self.host):
            self.assertEqual(
                mac.live(), {"model_reasoning_effort": "high", "personality": "b"}
            )
        self.assertIn(
            'codex-settings Codex model_reasoning_effort = "high"', self.laptop.log()
        )
        self.assertNotIn("model_reasoning_effort", self.host.log())

    def test_a_pull_settles_both_macs_commits_of_the_settings_file(self) -> None:
        repo = self.laptop.repo
        name = "scripts/setup/codex-settings.json"

        def git(*arguments: str, at: int = 0) -> None:
            _ = subprocess.run(
                ["git", "-C", str(repo), *arguments],
                capture_output=True,
                check=True,
                env={
                    "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
                    "HOME": str(self.laptop.home),
                    "GIT_AUTHOR_DATE": f"@{1_700_000_000 + at} +0000",
                    "GIT_COMMITTER_DATE": f"@{1_700_000_000 + at} +0000",
                },
            )

        def commit(settings: Settings, at: int) -> None:
            _ = (repo / name).write_text(json.dumps(settings, indent=2) + "\n")
            git("add", name)
            git("commit", "--quiet", "-m", "Synced", at=at)

        git("init", "--quiet", "--initial-branch=master")
        git("config", "maintenance.auto", "false")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.com")
        commit({"review_model": "gpt-7", "personality": "friendly"}, at=0)
        git("switch", "--quiet", "--create", "other")
        commit({"review_model": "gpt-8", "personality": "friendly"}, at=10)
        git("switch", "--quiet", "master")
        commit({"review_model": "gpt-9", "personality": "none"}, at=20)
        with self.assertRaises(subprocess.CalledProcessError):
            git("merge", "--no-edit", "other")
        _ = subprocess.run(
            [sys.executable, str(repo / "scripts/sync/merge-settings.py"), str(repo)],
            env={
                "HOME": str(self.laptop.home),
                "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
            },
            check=True,
        )
        self.assertEqual(
            self.laptop.shared(), {"review_model": "gpt-9", "personality": "none"}
        )


@final
class WritingTest(CodexSettingsTest):
    def test_a_refused_write_is_reported_and_lands_on_the_next_run(self) -> None:
        self.both_start_with(
            {"review_model": "gpt-6.3-astra", "personality": "friendly"}
        )
        self.laptop.set_live({"review_model": "gpt-7"})
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        refused = self.host.run_sync(REFUSED="review_model")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Invalid configuration: review_model", refused.stderr)
        self.assertEqual(
            self.host.live(),
            {"review_model": "gpt-6.3-astra", "personality": "friendly"},
        )
        self.assertEqual(self.host.shared(), {"review_model": "gpt-7"})
        self.host.sync()
        self.assertEqual(self.host.live(), {"review_model": "gpt-7"})

    def test_a_change_codex_makes_during_the_sync_is_not_overwritten(self) -> None:
        self.both_start_with({"review_model": "gpt-6.3-astra"})
        self.laptop.change({"review_model": "gpt-7"})
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        interrupted = self.host.run_sync(CODEX_WRITES='personality = "friendly"')
        self.assertEqual(interrupted.returncode, 1)
        self.assertFalse((self.host.home / "writes").exists())
        self.host.sync()
        self.assertEqual(
            self.host.live(), {"review_model": "gpt-7", "personality": "friendly"}
        )
        self.assertEqual(self.host.shared(), self.host.live())

    def test_undo_codex_refuses_newer_settings_and_restores_exact_bytes(self) -> None:
        self.both_start_with({"personality": "friendly"})
        original = self.host.config.read_bytes()
        self.laptop.change({"personality": "none"})
        self.send(self.laptop, self.host)
        (record,) = [
            p
            for p in (self.host.state / "undo").glob("*.plist")
            if cast("dict[str,object]", plistlib.loads(p.read_bytes()))["kind"]
            == "codex"
        ]
        command = [
            sys.executable,
            str(self.host.repo / "scripts/sync/undo-settings.py"),
            record.stem,
        ]
        env = {"HOME": str(self.host.home), "PATH": "/opt/homebrew/bin:/usr/bin:/bin"}
        self.host.set_live({"personality": "newer"})
        result = subprocess.run(command, env=env, capture_output=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.host.live(), {"personality": "newer"})
        self.host.set_live({"personality": "none"})
        _ = subprocess.run(command, env=env, capture_output=True, check=True)
        self.assertEqual(self.host.config.read_bytes(), original)

    def test_a_mac_without_codex_settings_gets_them_all(self) -> None:
        self.laptop.set_live({"review_model": "gpt-7", "tui": {"theme": "dracula"}})
        self.send(self.laptop, self.host)
        self.assertEqual(self.host.live(), self.laptop.live())
        self.assertFalse(
            (self.host.state / "codex-config-before-first-sync.toml").exists()
        )

    def test_the_file_is_kept_as_it_was_before_the_first_write(self) -> None:
        self.laptop.set_live({"review_model": "gpt-7"})
        self.host.set_live({"review_model": "gpt-6.3-astra", "personality": "friendly"})
        before = self.host.config.read_bytes()
        self.send(self.laptop, self.host)
        self.assertEqual(
            self.host.live(), {"review_model": "gpt-7", "personality": "friendly"}
        )
        self.laptop.change({"review_model": "gpt-8"})
        self.send(self.laptop, self.host)
        self.assertEqual(
            (self.host.state / "codex-config-before-first-sync.toml").read_bytes(),
            before,
        )

    def test_a_ci_runner_takes_the_settings_and_gives_none(self) -> None:
        self.laptop.set_live({"review_model": "gpt-7"})
        self.laptop.sync()
        self.runner.set_live({"personality": "friendly"})
        self.runner.pull_from(self.laptop)
        self.runner.sync()
        self.assertEqual(
            self.runner.live(), {"review_model": "gpt-7", "personality": "friendly"}
        )
        self.assertEqual(self.runner.shared(), {"review_model": "gpt-7"})

    def test_a_second_run_writes_nothing(self) -> None:
        self.both_start_with(joined(WRITTEN_BY_THE_MACHINE, {"review_model": "gpt-7"}))
        for mac in (self.laptop, self.host):
            mac.written.unlink()
            mac.sync()
            self.assertFalse((mac.home / "writes").exists())
            self.assertNotIn(str(mac.shared_file), mac.written.read_text())


if __name__ == "__main__":
    unittest.main()
