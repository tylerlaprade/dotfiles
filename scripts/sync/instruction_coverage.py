#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import cast

import antigravity_rules as agy

ROOT = Path(__file__).resolve().parents[2]
CARRIED = ROOT / "scripts/setup/codex-settings.json"
GUIDE = "AGENTS.md"
OVERRIDE = "AGENTS.override.md"
RULES = (GUIDE, "GEMINI.md")
RULE_BUDGET = 20_000
NAMES = (
    *RULES,
    OVERRIDE,
    ".agents/rules/*.md",
    ".agents/rules.json",
    ".codex/config.toml",
    ".claude/settings.local.json",
    ".claude/settings.json",
)
LINKS = {
    "CLAUDE": ".claude/CLAUDE.md",
    "CODEX": ".codex/AGENTS.md",
    "GROK": ".grok/rules/agents.md",
    "MUSE": ".config/muse/AGENTS.md",
}
OPEN_CODE = ".config/opencode/AGENTS.md"
REVIEWED = {
    "CLAUDE": "2.1.358",
    "GROK": "1.0.122",
    "MUSE": "1.5.5-R11585.1",
    "ANTIGRAVITY": "1.6.6",
    "OPENCODE": "2.7.0",
}
type Settings = dict[str, object]


def table(value: object) -> Settings:
    if not isinstance(value, dict):
        raise TypeError("Expected a settings table")
    return cast("Settings", value)


def json_settings(path: Path) -> Settings:
    data: object = json.loads(path.read_text())
    return table(data)


def contents(path: Path) -> bytes:
    value = path.read_bytes()
    if value.decode().strip() == "":
        raise ValueError(f"Empty instruction file: {path}")
    return value


def has_commit(repo: Path, env: dict[str, str]) -> bool:
    head = subprocess.run(
        ["git", "--git-dir=.git", "symbolic-ref", "--quiet", "HEAD"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if head.returncode == 1:
        return True
    head.check_returncode()
    branch = head.stdout.strip()
    if not branch.startswith("refs/heads/"):
        raise ValueError(f"Unexpected HEAD in {repo}: {branch}")
    ref = subprocess.run(
        ["git", "--git-dir=.git", "show-ref", "--exists", branch],
        cwd=repo,
        env=env,
        capture_output=True,
        check=False,
    )
    missing_ref = 2
    if ref.returncode == missing_ref:
        return False
    ref.check_returncode()
    return True


def inputs(repo: Path, *, untracked: bool, include_head: bool = False) -> set[Path]:
    if not include_head and not (repo / ".git").exists():
        return {file for name in NAMES for file in repo.rglob(name)}
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    files = subprocess.run(
        [
            "git",
            *(["--git-dir=.git"] if include_head else []),
            "ls-files",
            "-z",
            "--cached",
            *(["--with-tree=HEAD"] if include_head and has_commit(repo, env) else []),
            *(["--others", "--exclude-standard"] if untracked else []),
            "--",
            *NAMES,
            *(f"*/{name}" for name in NAMES),
        ],
        cwd=repo,
        capture_output=True,
        check=True,
        env=env,
    ).stdout
    return {repo / os.fsdecode(file) for file in files.split(b"\0") if file != b""}


def target_folder(target: Path, *, new: bool) -> Path:
    if (
        not target.is_absolute()
        or ".." in target.parts
        or target.parent.resolve(strict=True) != target.parent
        or target.is_symlink()
    ):
        raise ValueError(
            f"Name the absolute physical target without links or ..: {target}"
        )
    if new:
        try:
            _ = target.lstat()
        except FileNotFoundError:
            folder = target.parent.resolve(strict=True)
            if folder.is_dir():
                return folder
        raise ValueError(f"Expected a new file in an existing directory: {target}")
    actual = target.resolve(strict=True)
    if actual.is_dir():
        return actual
    if actual.is_file():
        return actual.parent
    raise ValueError(f"Expected a regular file or folder: {actual}")


def guide_chain(folder: Path) -> list[Path]:
    chain: list[Path] = []
    for parent in (folder, *folder.parents):
        chain.append(parent)
        try:
            _ = (parent / ".git").lstat()
        except FileNotFoundError:
            continue
        return list(reversed(chain))
    raise ValueError(f"No checkout for {folder}")


def current_guide(path: Path, root: Path, tracked: set[Path]) -> bytes | None:
    try:
        _ = path.lstat()
    except FileNotFoundError:
        if path in tracked:
            raise ValueError(f"Missing project guide: {path}") from None
        return None
    if path.name == OVERRIDE:
        raise ValueError(f"Resolve the project override before handoff: {path}")
    source = path.resolve(strict=True)
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError(f"Expected a guide within {root}: {path}")
    return contents(source)


def target_guides(paths: list[Path], new: list[Path]) -> dict[Path, bytes | None]:
    folders = [target_folder(path, new=False) for path in paths]
    folders.extend(target_folder(path, new=True) for path in new)
    tracked: dict[Path, set[Path]] = {}
    guides: dict[Path, bytes | None] = {}
    for folder in folders:
        chain = guide_chain(folder)
        root = chain[0]
        if root not in tracked:
            tracked[root] = inputs(root, untracked=False, include_head=True)
        for directory in chain:
            for name in (OVERRIDE, GUIDE):
                path = directory / name
                if path in guides:
                    continue
                body = current_guide(path, root, tracked[root])
                if body is not None or (name == GUIDE and directory == root):
                    guides[path] = body
    return guides


def read_guides(paths: list[Path], new: list[Path], *, index_only: bool) -> None:
    guides = target_guides(paths, new)
    print(f"Host {socket.gethostname()}")
    for path in paths:
        print(f"Target {path}")
    for path in new:
        print(f"New file {path}")
    for path, body in guides.items():
        if body is None:
            print(f"No root guide on disk, in the index or in HEAD: {path}")
            continue
        print(
            f"{hashlib.sha256(body).hexdigest()} {len(body)} bytes {len(body.splitlines())} lines {path}"
        )
    if not index_only:
        for path, body in guides.items():
            if body is None:
                continue
            print(f"\n{path}\n{body.decode()}")


def roots(code: Path) -> set[Path]:
    return {
        entry.parent for name in (".git", GUIDE) for entry in code.glob(f"*/{name}")
    }


def project_bytes(repo: Path, folder: Path) -> int:
    total = 0
    _ = folder.relative_to(repo)
    for directory in (folder, *folder.parents):
        for name in (OVERRIDE, GUIDE):
            file = directory / name
            if file.is_file() and file.resolve().is_relative_to(repo.resolve()):
                total += len(contents(file))
                break
        if directory == repo:
            return total
    raise ValueError(f"{folder} is outside {repo}")


def codex_limit(settings: Settings) -> int:
    limit = settings.get("project_doc_max_bytes", 32 * 1024)
    if type(limit) is not int or limit <= 0:
        raise ValueError("Expected a positive project_doc_max_bytes")
    return limit


def config_changes(path: Path, settings: Settings, *, base: bool = False) -> list[str]:
    changes = settings.keys() & {
        "project_doc_fallback_filenames",
        "project_root_markers",
        "instructions",
    }
    if not base:
        changes |= settings.keys() & {"project_doc_max_bytes"}
    return [
        f"Review Codex instruction discovery in {path}: {key}"
        for key in sorted(changes)
    ]


def claude_changes(path: Path, *, user: bool) -> list[str]:
    settings = json_settings(path)
    issues: list[str] = []
    if settings.get("claudeMdExcludes", []) != []:
        issues.append(f"Review Claude instruction exclusions in {path}")
    if user:
        plugin = "cc-plugin-agents-md@builtin"
        options = table(table(settings.get("pluginConfigs", {})).get(plugin, {}))
        if (
            table(options.get("options", {})).get("instructionFiles")
            != "claude-md-and-agents-md"
            or table(settings.get("enabledPlugins", {})).get(plugin) is False
        ):
            issues.append(f"Claude may skip AGENTS.md in {path}")
    return issues


def workspace(path: Path) -> Path:
    if path.parent.name == "rules" and path.parent.parent.name == ".agents":
        return path.parents[2]
    if path.parent.name == ".agents":
        return path.parents[1]
    return path.parent


def unique_size(rules: dict[Path, int]) -> int:
    return sum({path.resolve(): size for path, size in rules.items()}.values())


def combined_sizes(rules: dict[Path, int], global_size: int) -> dict[Path, int]:
    return {
        folder: global_size
        + unique_size(
            {
                path: size
                for path, size in rules.items()
                if folder.is_relative_to(workspace(path))
            }
        )
        for folder in {workspace(path) for path in rules}
    }


def rule_issues(path: Path, body: bytes) -> list[str]:
    problems: list[str] = []
    if body.startswith(b"---"):
        problems.append(f"Review Antigravity rule activation: {path}")
    if b"@[" in body:
        problems.append(f"Antigravity needs include expansion checked: {path}")
    if len(body) > agy.LIMIT:
        problems.append(f"Antigravity exceeds {agy.LIMIT} bytes: {path} ({len(body)})")
    return problems


def project_inputs(
    repo: Path, files: set[Path], rules: dict[Path, int] | None
) -> list[str]:
    problems: list[str] = []
    for path in sorted(files):
        if not path.resolve().is_relative_to(repo.resolve()):
            problems.append(f"Project instruction input outside the checkout: {path}")
            continue
        if path.name == "config.toml":
            problems.extend(config_changes(path, tomllib.loads(path.read_text())))
        elif path.name == "rules.json":
            problems.append(f"Review Antigravity discovery manifest: {path}")
        elif path.name.endswith(".json"):
            problems.extend(claude_changes(path, user=False))
        else:
            body = contents(path)
            if rules is not None and (
                path.name in RULES or path.parent.name == "rules"
            ):
                rules[path] = len(body)
                problems.extend(rule_issues(path, body))
    return problems


def report_size(workspace_name: str, size: int) -> None:
    print(
        f"Antigravity {workspace_name}: {size} bytes including personal rules. "
        f"Needs {size / RULE_BUDGET:.3f} bytes/token before wrappers. "
        f"Fit in {RULE_BUDGET} tokens unknown."
    )


def personal_bytes() -> int:
    return sum(map(len, agy.rendered(ROOT).values()))


def launch_rules(folder: Path) -> set[Path]:
    if not folder.is_dir():
        raise NotADirectoryError(folder)
    parents = (folder, *folder.parents)
    root = next(
        (
            directory
            for directory in parents
            if (directory / ".git").exists() or (directory / ".jj").exists()
        ),
        folder,
    )
    files: set[Path] = set()
    for directory in parents:
        for base in (directory, directory / ".agents"):
            files.update(
                base / name
                for name in RULES
                if (base / name).exists() or (base / name).is_symlink()
            )
        files.update((directory / ".agents/rules").glob("*.md"))
        manifest = directory / ".agents/rules.json"
        if manifest.exists():
            files.add(manifest)
        if directory == root:
            break
    return files


def launch_issues(folders: list[Path]) -> list[str]:
    files = {
        path for folder in folders for path in launch_rules(folder.resolve(strict=True))
    }
    rules: dict[Path, int] = {}
    issues = project_inputs(Path("/"), files, rules)
    report_size(" + ".join(map(str, folders)), personal_bytes() + unique_size(rules))
    return issues


def project_issues(
    repo: Path, limit: int, *, live: bool, require_root: bool = False
) -> list[str]:
    files = inputs(repo, untracked=live)
    rules: dict[Path, int] | None = {} if live else None
    problems = project_inputs(repo, files, rules)
    if rules is not None and len(rules) > 0:
        chains = combined_sizes(rules, personal_bytes())
        largest = max(sorted(chains), key=chains.__getitem__)
        report_size(str(largest), chains[largest])
    if require_root and not (repo / GUIDE).is_file():
        problems.append(f"Missing project guide: {repo / GUIDE}")
    for folder in sorted(
        {file.parent for file in files if file.name in (OVERRIDE, GUIDE)}
    ):
        size = project_bytes(repo, folder)
        if size > limit:
            problems.append(
                f"Codex cuts off project instructions at {limit} bytes: {folder} ({size})"
            )
    return problems


def global_issues(repo: Path, home: Path) -> list[str]:
    shared = repo / agy.SHARED
    expected = contents(shared)
    problems: list[str] = []
    for relative in sorted({*LINKS.values(), str(agy.SHARED)}):
        link = home / relative
        if not link.is_symlink() or link.resolve() != shared.resolve():
            problems.append(f"Expected {link} to link to {shared}")
    problems.extend(
        f"Review global instruction override: {path}"
        for path in (home / ".codex" / OVERRIDE, home / OPEN_CODE)
        if path.exists() or path.is_symlink()
    )
    for rule in (repo / ".claude/rules").rglob("*.md"):
        target = home / rule.relative_to(repo)
        if not target.is_file() or not target.samefile(rule):
            problems.append(f"Missing Claude rule link: {target}")
    for pattern in (
        ".gemini/AGENTS.md",
        ".gemini/config/GEMINI.md",
        ".gemini/config/rules.json",
        ".gemini/config/rules/*.md",
    ):
        problems.extend(
            f"Review extra Antigravity personal rule: {path}"
            for path in home.glob(pattern)
        )
    parts = agy.rendered(repo)
    if b"".join(parts.values()) != expected + b"\n" + contents(repo / agy.PRESENTATION):
        problems.append("Antigravity split loses or reorders instructions")
    for relative, data in parts.items():
        path = home / relative
        if not path.is_file() or path.read_bytes() != data or len(data) > agy.LIMIT:
            problems.append(f"Missing, stale or oversized Antigravity rule: {path}")
    return problems


def settings_issues(home: Path) -> list[str]:
    problems = claude_changes(home / ".claude/settings.json", user=True)
    grok: Settings = tomllib.loads((home / ".grok/config.toml").read_text())
    if (
        table(table(grok.get("compat", {})).get("claude", {})).get("agents")
        is not False
    ):
        problems.append("Grok may also read ~/.claude/CLAUDE.md")
    return problems


def codex_render(shared: Path, limit: int) -> bool:
    parent = "root-é"
    suffix = "end"
    minimum = len(parent.encode()) + len(suffix)
    if not minimum <= limit <= 1024 * 1024:
        raise ValueError(f"Cannot exercise Codex limit of {limit} in a bounded fixture")
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        config = home / ".codex"
        config.mkdir()
        (config / GUIDE).symlink_to(shared)
        _ = (config / "config.toml").write_text(f"project_doc_max_bytes = {limit}\n")
        root = home / "workspace"
        (root / ".git").mkdir(parents=True)
        child = root / "nested"
        child.mkdir()
        nested = "n" * (limit - minimum) + suffix
        _ = (root / GUIDE).write_text(parent)
        _ = (child / GUIDE).write_text("unused")
        _ = (child / OVERRIDE).write_text(nested)
        prompt = subprocess.run(
            ["codex", "debug", "prompt-input"],
            cwd=child,
            capture_output=True,
            env={
                "HOME": directory,
                "CODEX_HOME": str(config),
                "PATH": os.environ["PATH"],
            },
            check=True,
            timeout=30,
        )
        messages = cast("list[Settings]", json.loads(prompt.stdout))
        for message in messages:
            if message.get("role") == "user":
                parts = cast("list[Settings]", message["content"])
                text = str(parts[0]["text"])
                return (
                    shared.read_text().strip()
                    + "\n\n--- project-doc ---\n\n"
                    + parent
                    + "\n\n"
                    + nested
                    in text
                )
        return False


def version_issues(home: Path) -> list[str]:
    versions = {
        "CLAUDE": (home / ".local/bin/claude").readlink().name,
        "GROK": (home / ".local/bin/grok")
        .resolve(strict=True)
        .name.removeprefix("grok-")
        .split("-macos")[0],
        "MUSE": (home / ".local/bin/.muse-version").read_text().strip(),
    }
    for name, command in (
        ("ANTIGRAVITY", home / ".local/bin/agy"),
        ("OPENCODE", home / ".opencode/bin/opencode"),
    ):
        output = subprocess.run(
            [command, "--version"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        versions[name] = output.stdout.strip().removeprefix("opencode v")
    return [
        f"Recheck {name} instruction loading on {version} (docs/instruction-coverage.md)"
        for name, version in versions.items()
        if REVIEWED[name] != version
    ]


def codex_issues(home: Path, limit: int) -> list[str]:
    config = home / ".codex/config.toml"
    settings = tomllib.loads(config.read_text())
    problems = config_changes(config, settings, base=True)
    if limit != codex_limit(settings):
        problems.append(
            f"Codex project budget differs from dotfiles: {codex_limit(settings)} instead of {limit}"
        )
    profiles = sorted((home / ".codex").glob("worker-*.config.toml"))
    problems.extend(
        f"Codex worker settings link to a missing file: {path}"
        for path in profiles
        if not path.exists()
    )
    for worker in sorted({path.resolve() for path in profiles if path.exists()}):
        problems.extend(config_changes(worker, tomllib.loads(worker.read_text())))
    if not codex_render(ROOT / agy.SHARED, codex_limit(settings)):
        problems.append(
            "Codex prompt-input did not deliver complete global, root and nested instructions"
        )
    return problems


def audit() -> list[str]:
    home = Path.home()
    problems: list[str] = []
    limit = codex_limit(json_settings(CARRIED))
    try:
        problems.extend(codex_issues(home, limit))
    except (TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        problems.append(f"Cannot verify Codex: {error}")
    try:
        problems.extend(version_issues(home))
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"Cannot verify installed versions: {error}")
    problems.extend(global_issues(ROOT, home))
    problems.extend(settings_issues(home))
    for repo in sorted(roots(home / "Code") | {ROOT}):
        try:
            problems.extend(project_issues(repo, limit, live=True))
        except (TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
            problems.append(f"Cannot verify {repo}: {error}")
    return problems


def snapshot_issues() -> list[str]:
    settings = json_settings(CARRIED)
    problems = config_changes(CARRIED, settings, base=True)
    problems.extend(settings_issues(ROOT))
    problems.extend(
        project_issues(ROOT, codex_limit(settings), live=False, require_root=True)
    )
    return problems


class Options(argparse.Namespace):
    read: list[Path] | None = None
    new: list[Path] | None = None
    index_only: bool = False
    snapshot: bool = False
    project: Path | None = None
    workspace: Path | None = None
    add_dir: list[Path] | None = None


def main() -> int:
    parser = argparse.ArgumentParser(
        epilog=(
            "For --read, use absolute physical paths on the host doing the work. "
            "For a new file give its existing parent and --new FILE. "
            "With --index-only, read each listed guide you lack or whose hash changed. "
            "Read clipped files in sections. Follow only documents required for this decision. "
            "Check those separately with shasum -a 256 FILE ... on the same host. "
            "Resolve missing guides, overrides or exclusions at the source. "
            "A missing root in a new project can be intentional."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    _ = mode.add_argument(
        "--snapshot",
        action="store_true",
        help="Check the carried settings and dotfiles guides before a push",
    )
    _ = mode.add_argument(
        "--workspace", type=Path, help="Check Antigravity for this starting directory"
    )
    _ = parser.add_argument(
        "--add-dir",
        type=Path,
        action="append",
        help="Include another Antigravity workspace",
    )
    _ = mode.add_argument(
        "--project", type=Path, help="Check one project and require its root AGENTS.md"
    )
    _ = mode.add_argument(
        "--read",
        nargs="+",
        type=Path,
        help="Read project guides for existing target paths",
    )
    _ = parser.add_argument(
        "--new",
        action="append",
        type=Path,
        help="Add a new file in an existing directory",
    )
    _ = parser.add_argument(
        "--index-only",
        action="store_true",
        help="Show paths and content hashes without guide text",
    )
    options = parser.parse_args(namespace=Options())
    if options.read is None and (options.new is not None or options.index_only):
        parser.error("--new and --index-only require --read")
    if options.workspace is not None:
        problems = launch_issues(
            [options.workspace, *([] if options.add_dir is None else options.add_dir)]
        )
    elif options.add_dir is not None:
        parser.error("--add-dir needs --workspace")
    elif options.read is not None:
        try:
            read_guides(
                options.read,
                [] if options.new is None else options.new,
                index_only=options.index_only,
            )
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            sys.exit(f"Cannot read project guides: {error}")
        return 0
    elif options.snapshot:
        problems = snapshot_issues()
    elif options.project is None:
        problems = audit()
    else:
        carried = json_settings(CARRIED)
        problems = project_issues(
            options.project.resolve(strict=True),
            codex_limit(carried),
            live=True,
            require_root=True,
        )
    for issue in sorted(set(problems)):
        print(issue, file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
