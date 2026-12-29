#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import hashlib
import html
import json
import platform
import plistlib
import re
import socket
import subprocess
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import TYPE_CHECKING, NamedTuple, cast

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[2]
STATE = Path.home() / ".local/state/dotfiles-sync/recovery-updates.json"
HEX_DEV = "https://anoma.ly/hex/dev"
REX_FEED = "https://blob.superlogical.com/public/rex-app"
REX_NOTES = "https://www.superlogical.com/rex/changelog?platform=mac"
CLAUDE_REPO = "anthropics/claude-code"
HEX_REPO = "anomalyco/hex"
DRAFT_LOSS = re.compile(
    r"\b(?:drafts?|input|buffers?|recordings?|audio|dictation|transcripts?|messages?|history|edits?|files?|scrollback)\b",
    re.IGNORECASE,
)
DATA_LOSS = re.compile(
    r"\b(?:los(?:e|es|ing|t)|drop(?:s|ped|ping)|discard\w*|truncat\w*|overwrit\w*|disappear\w*|eras\w*)\b",
    re.IGNORECASE,
)
INTERRUPTION = re.compile(
    r"\b(?:crash\w*|killed|reboot\w*|restart\w*|disconnect\w*)\b", re.IGNORECASE
)
RECOVERY = re.compile(
    r"\b(?:resum\w+|recov\w+|restor\w+|replay\w+|again|tailnet|scrollback)\b",
    re.IGNORECASE,
)
OTHER_OS = re.compile(r"\b(?:linux|windows|android|ios)\b", re.IGNORECASE)
MAC = re.compile(r"\b(?:mac|macos|apple)\b", re.IGNORECASE)


class Release(NamedTuple):
    version: tuple[int, ...]
    label: str
    url: str
    lines: list[str]


class Finding(NamedTuple):
    key: str
    evidence: str
    fingerprint: str


class Check(NamedTuple):
    name: str
    observe: Callable[[], list[Finding]]
    release_tool: str = ""


def command(*args: str) -> str:
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=60, check=True
    )
    return result.stdout.strip()


def fetch(url: str) -> str:
    return command(
        "curl",
        "--fail",
        "--silent",
        "--show-error",
        "--location",
        "--max-time",
        "12",
        "--retry",
        "2",
        url,
    )


def github(path: str) -> object:
    return json.loads(command("gh", "api", path))


def as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("expected an upstream object")
    return cast("dict[str, object]", value)


def as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected an upstream list")
    return cast("list[object]", value)


def version(label: str) -> tuple[int, ...]:
    if re.fullmatch(r"\d+(?:\.\d+)*", label) is None:
        raise ValueError("expected a numeric version")
    return tuple(map(int, label.split(".")))


def bundle(app: str) -> dict[str, object]:
    path = Path("/Applications") / f"{app}.app/Contents/Info.plist"
    info: object = plistlib.loads(path.read_bytes()) if path.exists() else {}
    return as_dict(info)


def watched_issue(repo: str, number: int, observed: str, concern: str) -> Finding:
    path = f"{repo}/issues/{number}"
    issue = as_dict(github(f"repos/{path}"))
    state = issue["state"]
    if state not in ("open", "closed"):
        raise ValueError("unexpected issue state")
    comments = cast("int", issue["comments"])
    replies = "comment" if comments == 1 else "comments"
    snapshot = [state, issue["state_reason"], issue["body"], comments]
    fingerprint = hashlib.sha256(json.dumps(snapshot).encode()).hexdigest()
    return Finding(
        path,
        f"{observed}: {concern}. Upstream issue is {state} ({comments} {replies}). "
        f"Review the thread for any shipped fix and verify the affected behavior. https://github.com/{path}",
        fingerprint,
    )


def recoverable_change(line: str) -> bool:
    if OTHER_OS.search(line) is not None and MAC.search(line) is None:
        return False
    return (
        DRAFT_LOSS.search(line) is not None and DATA_LOSS.search(line) is not None
    ) or (INTERRUPTION.search(line) is not None and RECOVERY.search(line) is not None)


def release_findings(
    tool: str, observed: str, installed: tuple[int, ...], releases: list[Release]
) -> list[Finding]:
    findings: dict[str, Finding] = {}
    for release in sorted(releases):
        if release.version <= installed:
            continue
        matches = {
            " ".join(line.split()) for line in release.lines if recoverable_change(line)
        }
        if len(matches) == 0:
            continue
        fingerprint = hashlib.sha256("\n".join(sorted(matches)).encode()).hexdigest()
        if fingerprint not in findings:
            findings[fingerprint] = Finding(
                f"{tool}/{fingerprint}",
                f"{tool} {observed} is older than {release.label}, whose notes mention possible changes to "
                f"data loss or interrupted work. Review the release for applicability. {release.url}",
                fingerprint,
            )
    return list(findings.values())


def github_releases(repo: str) -> list[Release]:
    releases = []
    for entry in as_list(github(f"repos/{repo}/releases?per_page=20")):
        release = as_dict(entry)
        tag = str(release["tag_name"])
        if (
            re.fullmatch(r"v\d+\.\d+\.\d+", tag) is not None
            and release["prerelease"] is False
        ):
            notes = str(release["body"])
            releases.append(
                Release(
                    version(tag[1:]),
                    tag,
                    f"https://github.com/{repo}/releases/tag/{tag}",
                    notes.splitlines(),
                )
            )
    if len(releases) == 0:
        raise ValueError("no supported GitHub release tags found")
    return releases


def html_items(section: str) -> list[str]:
    return [
        html.unescape(re.sub(r"<[^>]+>", "", item[1]))
        for item in re.finditer(r"<li>(.*?)</li>", section, flags=re.DOTALL)
    ]


def hex_dev_releases(page: str) -> list[Release]:
    return [
        Release(version(item[2]), item[1], f"{HEX_DEV}#{item[1]}", html_items(item[3]))
        for item in re.finditer(
            r'<section id="(0\.0\.0-dev-(\d+))">(.*?)</section>', page, flags=re.DOTALL
        )
    ]


def rex_releases(feed: str, page: str, macos: tuple[int, ...]) -> list[Release]:
    builds = {
        build.group(1)
        for item in re.finditer(r"<item>(.*?)</item>", feed, flags=re.DOTALL)
        if (build := re.search(r"<sparkle:version>(\d+)</sparkle:version>", item[1]))
        is not None
        and (
            minimum := re.search(
                r"<sparkle:minimumSystemVersion>([^<]+)</sparkle:minimumSystemVersion>",
                item[1],
            )
        )
        is not None
        and version(minimum[1]) <= macos
    }
    if len(builds) == 0:
        raise ValueError("no compatible Rex build in update feed")
    latest = max(map(int, builds))
    releases = []
    for article in re.finditer(r"<article>(.*?)</article>", page, flags=re.DOTALL):
        heading = re.search(
            r'<h2[^>]*><a href="(#mac-[.\w-]+)"[^>]*>[^<]+</a>.*?Build (\d+)</span>',
            article[1],
            flags=re.DOTALL,
        )
        if heading is None:
            continue
        build: str = heading.group(2)
        if build in builds:
            builds.remove(build)
            releases.append(
                Release(
                    version(build),
                    f"build {build}",
                    f"{REX_NOTES}{heading[1]}",
                    html_items(article[1]),
                )
            )
    if str(latest) in builds:
        raise ValueError("Rex changelog does not include the latest compatible build")
    return releases


def hex_updates(observed: str) -> list[Finding]:
    if observed.startswith("0.0.0-dev-"):
        installed = version(observed.removeprefix("0.0.0-dev-"))
        releases = hex_dev_releases(fetch(HEX_DEV))
        if len(releases) == 0:
            raise ValueError("no Hex dev builds in the changelog")
    else:
        installed = version(observed)
        releases = github_releases(HEX_REPO)
    return release_findings("Hex", observed, installed, releases)


def rex_updates(observed: str, feed: str) -> list[Finding]:
    if (
        re.fullmatch(
            rf"{re.escape(REX_FEED)}/(?:stable|preview)-arm64/appcast\.xml", feed
        )
        is None
    ):
        raise ValueError("Rex is using an unsupported update feed")
    releases = rex_releases(
        fetch(feed), fetch(REX_NOTES), version(platform.mac_ver()[0])
    )
    return release_findings("Rex", f"build {observed}", version(observed), releases)


def codex_worker_policy() -> list[Finding]:
    setup = ROOT / "scripts/setup"
    if time() >= int((setup / "codex-worker-until").read_text()):
        return []
    cli = command(str(Path.home() / ".local/bin/codex"), "--version")
    match = re.fullmatch(r"codex-cli (\d+\.\d+\.\d+)", cli)
    if match is None:
        raise ValueError(f"unexpected Codex version: {cli!r}")
    url = (
        f"https://raw.githubusercontent.com/openai/codex/rust-v{match[1]}/"
        "codex-rs/prompts/templates/guardian/policy.md"
    )
    upstream = fetch(url).strip()
    if upstream == "":
        raise ValueError(f"empty policy from {url}")
    profile: dict[str, object] = tomllib.loads(
        (setup / "codex-worker.config.toml").read_text()
    )
    policy = as_dict(profile["auto_review"])["policy"]
    if not isinstance(policy, str):
        raise TypeError("expected a worker policy string")
    marker = re.search(r"^## Worker additions[ \t]*$", policy, re.MULTILINE)
    if marker is None:
        raise ValueError("missing ## Worker additions in worker policy")
    if policy[: marker.start()].strip() == upstream:
        return []
    return [
        Finding(
            "Codex/worker-policy",
            f"Codex {match[1]} auto-review policy differs from the worker profile. "
            f"Review the changes before updating scripts/setup/codex-worker.config.toml. {url}",
            hashlib.sha256(upstream.encode()).hexdigest(),
        )
    ]


def collect() -> tuple[list[Finding], set[str], list[str]]:
    findings: list[Finding] = []
    releases_observed: set[str] = set()
    errors: list[str] = []
    for check in checks():
        try:
            findings.extend(check.observe())
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            subprocess.SubprocessError,
        ) as error:
            errors.append(f"{check.name}: {error}")
        else:
            if check.release_tool != "":
                releases_observed.add(check.release_tool)
    return findings, releases_observed, errors


def checks() -> list[Check]:
    hex_info = bundle("Hex")
    rex_info = bundle("Rex")
    claude_path = Path.home() / ".local/bin/claude"
    result = [Check("Codex worker policy", codex_worker_policy, "Codex")]
    if len(hex_info) > 0:
        hex_version = str(hex_info["CFBundleShortVersionString"])
        print(f"Hex {hex_version}")
        result.extend(
            (
                Check(
                    "Hex issue",
                    lambda: [
                        watched_issue(
                            HEX_REPO,
                            4113,
                            f"Hex {hex_version}",
                            "unfinished dictation audio can be lost",
                        )
                    ],
                ),
                Check("Hex releases", lambda: hex_updates(hex_version), "Hex"),
            )
        )
    if claude_path.exists():
        claude = command(str(claude_path), "--version").split()[0]
        print(f"Claude Code {claude}")
        result.extend(
            (
                Check(
                    "Claude draft issue",
                    lambda: [
                        watched_issue(
                            CLAUDE_REPO,
                            107169,
                            f"Claude Code {claude}",
                            "unsent drafts may be lost when the CLI exits",
                        )
                    ],
                ),
                Check(
                    "Claude releases",
                    lambda: release_findings(
                        "Claude Code",
                        claude,
                        version(claude),
                        github_releases(CLAUDE_REPO),
                    ),
                    "Claude Code",
                ),
            )
        )
    if len(rex_info) > 0:
        rex_build = str(rex_info["CFBundleVersion"])
        rex_feed = str(rex_info["SUFeedURL"])
        print(f"Rex build {rex_build}")
        result.append(
            Check("Rex releases", lambda: rex_updates(rex_build, rex_feed), "Rex")
        )
    return result


def report(findings: list[Finding]) -> None:
    host = socket.gethostname().split(".")[0]
    evidence = "\n\n".join(finding.evidence for finding in findings)
    receipt = command(
        str(ROOT / "scripts/bin/agent-ledger"),
        "feedback",
        "--as",
        "recovery update check",
        "--project",
        "dotfiles",
        "--fit-summary",
        "--evidence",
        evidence,
        f"Recovery updates on {host}: {len(findings)} changed upstream findings",
    )
    if not receipt.startswith("https://github.com/"):
        raise ValueError("agent ledger returned no filing receipt")
    print(receipt)


def run(*, dry_run: bool) -> int:
    persisted: object = json.loads(STATE.read_text()) if STATE.exists() else {}
    state = as_dict(persisted)
    today = datetime.now(UTC).astimezone().date().isoformat()
    if not dry_run and state.get("checked") == today:
        return 0
    reported = as_dict(state.get("reported", {}))
    findings, releases_observed, errors = collect()
    new = [
        finding
        for finding in findings
        if reported.get(finding.key) != finding.fingerprint
    ]
    if dry_run:
        print(
            "\n\n".join(finding.evidence for finding in new)
            if len(new) > 0
            else "No new recovery findings."
        )
    else:
        if len(new) > 0:
            report(new)
            reported.update({finding.key: finding.fingerprint for finding in new})
        applicable = {finding.key for finding in findings}
        reported = {
            key: fingerprint
            for key, fingerprint in reported.items()
            if key.partition("/")[0] not in releases_observed or key in applicable
        }
        STATE.parent.mkdir(parents=True, exist_ok=True)
        pending = STATE.with_suffix(".tmp")
        pending.write_text(
            json.dumps(
                {"checked": "" if len(errors) > 0 else today, "reported": reported}
            )
            + "\n"
        )
        pending.replace(STATE)
    for error in errors:
        print(f"Recovery update check: {error}", file=sys.stderr)
    return int(bool(errors))


class Options(argparse.Namespace):
    dry_run: bool = False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args(namespace=Options())
    sys.exit(run(dry_run=options.dry_run))
