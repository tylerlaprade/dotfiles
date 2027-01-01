#!/usr/bin/python3
"""A stand-in for each program that would take the offline Mac check onto the network, chosen by the name it runs as.

check.sh links this file under each name: the system tools curl, ssh, softwareupdate, launchctl, codesign and spctl,
the installers its stand-in curl serves, Homebrew, and every program those install. Each answers only the calls the
setup is known to make, the way the real program answers a fresh Mac with no network and no sign-ins. Every call goes
to calls.log. A call with no answer goes to unanswered.log and fails, and check.sh fails the check over it even when
the caller went on, so a stand-in never hides a change in what the setup asks of the world.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

STATE = Path("/Users/Shared/offline-mac")
STANDIN = STATE / "standin.py"
HOMEBREW = Path("/opt/homebrew")
IMAGE_BIN = HOMEBREW / "bin.image"
HOME = Path.home()
CARGO_BIN = HOME / ".cargo/bin"
TARGET = "aarch64-apple-darwin"
NO_ANSWER = 1
CURL_NO_ANSWER = 6
SSH_FAILED = 255
SERVICE_NOT_FOUND = 113
SIGNED_OUT = 1
STAND_IN_FORMULAE = ("gh", "mas", "uv")
TEAM_MARK = "Contents/offline-mac-team"
RUSTUP_PROXIES = [
    "cargo",
    "cargo-clippy",
    "cargo-fmt",
    "cargo-miri",
    "clippy-driver",
    "rls",
    "rust-analyzer",
    "rust-gdb",
    "rust-gdbgui",
    "rust-lldb",
    "rustc",
    "rustdoc",
    "rustfmt",
]
CRATE_PROGRAMS = {
    "cargo-binstall": ["cargo-binstall"],
    "cargo-insta": ["cargo-insta"],
    "cargo-update": ["cargo-install-update", "cargo-install-update-config"],
    "commit-fix": ["commit-fix"],
    "session-guard": ["session-guard"],
}
FIXED_ANSWERS = {
    "agy": {"update": ""},
    "browse": {
        "install --agent claude codex grok opencode antigravity --no-open --no-wait --no-modify-path": "",
    },
    "bun": {"upgrade": ""},
    "bunx": {"playwright@latest install --only-shell chromium": ""},
    "claude": {"update": ""},
    "codex": {"update": ""},
    "grok": {"models": "You are not authenticated.\n", "update": ""},
    "hex": {
        "settings list --json": '{"settings": []}\n',
        "vocabulary list --json": "[]\n",
    },
    "hx": {"--version": "helix 0.0.0\n"},
    "muse": {"--version": "muse 0.0.0\n"},
    "opencode": {"upgrade": ""},
    "rex": {"--autostart=false client ls --json": '{"clients": []}\n'},
    "session-guard": {"install-hooks": "", "install --terminal rex": ""},
    "softwareupdate": {
        "--list": "Software Update Tool\n\nFinding available software\nNo new software available.\n"
    },
}
CODEX_RESULTS: dict[str, object] = {
    "initialize": {},
    "hooks/list": {"data": [{"hooks": []}]},
    "config/read": {"layers": [{"name": {"type": "user"}, "version": "offline"}]},
    "config/batchWrite": {},
}
CURL_VALUE_OPTIONS = {
    "-o",
    "--output",
    "-w",
    "--write-out",
    "--retry",
    "--proto",
    "-H",
    "--header",
    "-A",
    "-m",
}
SESSION_COMMANDS = ("bootstrap", "bootout", "print")
BREW_RECORDED = (
    ["update", "--quiet"],
    ["upgrade", "--yes", "--no-quit"],
    ["outdated", "--cask", "--greedy-auto-updates", "--quiet"],
)
TRUST_KINDS = {
    "--tap": "trustedtaps",
    "--formula": "trustedformulae",
    "--cask": "trustedcasks",
}

State = dict[str, list[str]]


class NoAnswerError(Exception):
    pass


@dataclass
class CurlCall:
    urls: list[str] = field(default_factory=list)
    output: str | None = None
    write_out: str = ""
    head: bool = False


def record(path: str, line: str) -> None:
    with (STATE / path).open("a") as log:
        _ = log.write(line + "\n")


def load(name: str, empty: State) -> State:
    path = STATE / f"{name}.json"
    return cast("State", json.loads(path.read_text())) if path.exists() else empty


def save(name: str, state: State) -> None:
    _ = (STATE / f"{name}.json").write_text(
        json.dumps(state, indent=2, sort_keys=True) + "\n"
    )


def add(items: list[str], item: str) -> None:
    if item not in items:
        items.append(item)


def link(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.exists():
        path.unlink()
    path.symlink_to(target)


def one_more(arguments: list[str], *first: str) -> bool:
    return arguments[: len(first)] == list(first) and len(arguments[len(first) :]) == 1


def fixed(name: str, arguments: list[str]) -> None:
    answers = FIXED_ANSWERS.get(name, {})
    call = " ".join(arguments)
    if call not in answers:
        raise NoAnswerError
    _ = sys.stdout.write(answers[call])


def url_table() -> list[list[str]]:
    return [line.split("\t") for line in (STATE / "urls.tsv").read_text().splitlines()]


def resolve(url: str) -> str:
    for kind, known, answer in url_table():
        if kind == "redirect" and url == known:
            return answer
    return url


def fixture(url: str) -> Path:
    for kind, known, answer in url_table():
        if kind == "file" and url == known:
            return Path(answer)
        if kind == "tree" and url.startswith(known):
            return Path(answer) / url[len(known) :]
    raise NoAnswerError


def parse_curl(arguments: list[str]) -> CurlCall:
    call = CurlCall()
    words = iter(arguments)
    for word in words:
        if word in CURL_VALUE_OPTIONS:
            value = next(words)
            if word in ("-o", "--output"):
                call.output = value
            if word in ("-w", "--write-out"):
                call.write_out = value
        elif word.startswith(("http://", "https://")):
            call.urls.append(word)
        elif word.startswith("-") and not word.startswith("--") and "I" in word:
            call.head = True
    return call


def curl(arguments: list[str]) -> None:
    call = parse_curl(arguments)
    if len(call.urls) != 1 or call.write_out not in ("", "%{url_effective}"):
        raise NoAnswerError
    effective = resolve(call.urls[0])
    body = fixture(effective)
    if not body.is_file():
        raise NoAnswerError
    if not call.head and call.output is None:
        _ = sys.stdout.buffer.write(body.read_bytes())
    elif not call.head and call.output != "/dev/null":
        _ = shutil.copyfile(body, str(call.output))
    if call.write_out != "":
        _ = sys.stdout.write(effective)


def launchd_label(target: str) -> str:
    if target.endswith(".plist"):
        with Path(target).open("rb") as plist:
            return str(cast("dict[str, object]", plistlib.load(plist))["Label"])
    return target.split("/", 2)[-1]


def launchctl(arguments: list[str]) -> None:
    command, domain = [*arguments, "", ""][:2]
    labelled = domain.count("/") > 1 or len(arguments[2:]) == 1
    if command not in SESSION_COMMANDS or not domain.startswith("gui/") or not labelled:
        os.execv("/bin/launchctl", ["launchctl", *arguments])
    state = load("launchd", {"loaded": []})
    label = launchd_label(arguments[-1])
    if command == "bootstrap":
        add(state["loaded"], label)
    elif command == "bootout" and label in state["loaded"]:
        state["loaded"].remove(label)
    elif command == "print" and label not in state["loaded"]:
        print(
            f'Bad request.\nCould not find service "{label}" in domain for user gui',
            file=sys.stderr,
        )
        sys.exit(SERVICE_NOT_FOUND)
    elif command == "print":
        print(f"{domain} = {{\n\tstate = not running\n}}")
    save("launchd", state)


def signed_by_stand_in(arguments: list[str]) -> Path | None:
    for word in arguments:
        if (Path(word) / TEAM_MARK).is_file():
            return Path(word)
    return None


def codesign(arguments: list[str]) -> None:
    if (
        arguments[:1] == ["--verify"]
        and arguments[-1] == str(CARGO_BIN / "session-guard")
        and (CARGO_BIN / "session-guard").resolve() == STANDIN
    ):
        return
    app = signed_by_stand_in(arguments)
    if app is None:
        os.execv("/usr/bin/codesign", ["codesign", *arguments])
    if arguments[0] == "-dv":
        team = (app / TEAM_MARK).read_text().strip()
        print(f"Executable={app}\nTeamIdentifier={team}", file=sys.stderr)
    elif arguments[0] != "--verify":
        raise NoAnswerError


def spctl(arguments: list[str]) -> None:
    if signed_by_stand_in(arguments) is None:
        os.execv("/usr/sbin/spctl", ["spctl", *arguments])
    if arguments[:3] != ["--assess", "--type", "execute"]:
        raise NoAnswerError


def ssh(arguments: list[str]) -> None:
    if "git@github.com" not in arguments:
        raise NoAnswerError
    print("git@github.com: Permission denied (publickey).", file=sys.stderr)
    sys.exit(SSH_FAILED)


def gh(arguments: list[str]) -> None:
    if arguments != ["auth", "status"]:
        raise NoAnswerError
    print(
        "You are not logged into any GitHub hosts. To log in, run: gh auth login",
        file=sys.stderr,
    )
    sys.exit(SIGNED_OUT)


def install_formula(full_name: str) -> None:
    name = full_name.rsplit("/", 1)[-1]
    opt = HOMEBREW / "opt" / name
    if name in STAND_IN_FORMULAE or not opt.is_symlink():
        link(HOMEBREW / "bin" / name, STANDIN)
        return
    keg = f"/Cellar/{opt.readlink().parent.name}/"
    for program in IMAGE_BIN.iterdir():
        if program.is_symlink() and keg in str(program.readlink()):
            link(HOMEBREW / "bin" / program.name, program.readlink())


def brew_bundle(state: State) -> None:
    bundle = re.sub(
        r'(?m)^unless ENV\["GITHUB_ACTIONS"\]\n(?:[ \t]+mas "[^"\n]+", id: [0-9]+\n)+end$',
        "",
        sys.stdin.read(),
    )
    for line in bundle.splitlines():
        words = line.split()
        if len(words) == 0 or words[0].startswith("#"):
            continue
        kind, name = words[0], words[1].strip('"')
        if kind == "tap":
            add(state["taps"], name)
        elif kind == "brew":
            add(state["formulae"], name)
            install_formula(name)
        elif kind == "cask":
            add(state["casks"], name)
        else:
            raise NoAnswerError


def brew_list(state: State, arguments: list[str]) -> None:
    kept = state["formulae"] if arguments[1] == "--formula" else state["casks"]
    full = "--full-name" in arguments
    _ = sys.stdout.write(
        "".join(
            f"{name if full else name.rsplit('/', 1)[-1]}\n" for name in sorted(kept)
        )
    )


def brew(arguments: list[str]) -> None:
    empty: State = {
        kind: [] for kind in ("taps", "formulae", "casks", *TRUST_KINDS.values())
    }
    state = load("brew", empty)
    if arguments in (["shellenv"], ["shellenv", "zsh"]):
        print(
            'export HOMEBREW_PREFIX="/opt/homebrew";\nexport PATH="/opt/homebrew/bin:/opt/homebrew/sbin${PATH+:$PATH}";'
        )
    elif arguments == ["tap"]:
        _ = sys.stdout.write("".join(f"{tap}\n" for tap in sorted(state["taps"])))
    elif one_more(arguments, "tap"):
        add(state["taps"], arguments[1])
    elif arguments[:1] == ["bundle"] and "--file=-" in arguments:
        brew_bundle(state)
    elif arguments[:1] == ["list"] and arguments[1:2] in (["--formula"], ["--cask"]):
        brew_list(state, arguments)
    elif arguments == ["trust", "--json=v1"]:
        print(json.dumps({kind: state[kind] for kind in TRUST_KINDS.values()}))
    elif one_more(arguments, "trust", *arguments[1:2]) and arguments[1] in TRUST_KINDS:
        add(state[TRUST_KINDS[arguments[1]]], arguments[2])
    elif arguments not in BREW_RECORDED:
        raise NoAnswerError
    save("brew", state)


def install_crate(state: State, crate: str) -> None:
    if crate not in CRATE_PROGRAMS:
        raise NoAnswerError
    add(state["crates"], crate)
    for program in CRATE_PROGRAMS[crate]:
        link(CARGO_BIN / program, STANDIN)


def cargo(arguments: list[str], state: State) -> None:
    if arguments == ["install", "--list"]:
        for crate in sorted(state["crates"]):
            print(f"{crate} v0.0.0:")
            _ = sys.stdout.write(
                "".join(f"    {program}\n" for program in CRATE_PROGRAMS[crate])
            )
    elif one_more(arguments, "install"):
        install_crate(state, arguments[1])
    elif one_more(arguments, "install", "--git"):
        install_crate(
            state, arguments[2].rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
        )
    elif arguments[:2] == ["binstall", "-y"]:
        for crate in arguments[2:]:
            install_crate(state, crate)
    elif arguments == ["install-update", "--version"]:
        print("cargo-install-update 0.0.0")
    elif arguments != ["install-update", "--all"]:
        raise NoAnswerError


def rustup(arguments: list[str], state: State) -> None:
    if arguments == ["component", "list", "--installed"]:
        _ = sys.stdout.write(
            "".join(
                f"{component}-{TARGET}\n" for component in sorted(state["components"])
            )
        )
    elif arguments[:2] == ["component", "add"]:
        for component in arguments[2:]:
            add(state["components"], component)
    elif arguments == ["completions", "zsh", "cargo"]:
        print("#compdef cargo")
    elif arguments == ["toolchain", "list"]:
        print(f"stable-{TARGET} (active, default)")
    elif arguments not in (["set", "profile", "minimal"], ["update"]):
        raise NoAnswerError


def rust(name: str, arguments: list[str]) -> None:
    state = load("rust", {"components": ["cargo", "rust-std", "rustc"], "crates": []})
    if name == "rustup":
        rustup(arguments, state)
    elif name == "cargo":
        cargo(arguments, state)
    else:
        raise NoAnswerError
    save("rust", state)


def uv(arguments: list[str]) -> None:
    state = load("uv", {"tools": []})
    if one_more(arguments, "tool", "install"):
        tool = arguments[2]
        add(state["tools"], tool)
        program = HOME / ".local/share/uv/tools" / tool / "bin" / tool
        link(program, STANDIN)
        link(HOME / ".local/bin" / tool, program)
    elif arguments == ["tool", "list"]:
        _ = sys.stdout.write(
            "".join(f"{tool} v0.0.0\n- {tool}\n" for tool in sorted(state["tools"]))
        )
    elif arguments not in (["tool", "upgrade", "--all"], ["cache", "prune"]):
        raise NoAnswerError
    save("uv", state)


def write_codex_config(params: dict[str, object]) -> None:
    edits = cast("list[dict[str, object]]", params["edits"])
    config = HOME / ".codex/config.toml"
    with config.open("a") as settings:
        for edit in edits:
            _ = settings.write(f"{edit['keyPath']} = {json.dumps(edit['value'])}\n")


def codex_app_server() -> None:
    for line in sys.stdin:
        message = cast("dict[str, object]", json.loads(line))
        method = str(message.get("method"))
        if "id" not in message:
            continue
        if method not in CODEX_RESULTS:
            record("unanswered.log", f"codex app-server {line.strip()}")
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"message": "no offline answer"},
            }
        else:
            if method == "config/batchWrite":
                write_codex_config(cast("dict[str, object]", message["params"]))
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "result": CODEX_RESULTS[method],
            }
        _ = sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


def codex(arguments: list[str]) -> None:
    if arguments == ["app-server"]:
        codex_app_server()
    else:
        fixed("codex", arguments)


def install_homebrew() -> None:
    link(HOMEBREW / "bin/brew", STANDIN)
    # Scripts such as update-helix.sh set a PATH without /usr/local/bin, so the stand-in curl also waits ahead of
    # /usr/bin in Homebrew's bin, which a real Homebrew leaves without a curl.
    link(HOMEBREW / "bin/curl", STANDIN)


def install_rustup() -> None:
    link(CARGO_BIN / "rustup", STANDIN)
    for proxy in RUSTUP_PROXIES:
        link(CARGO_BIN / proxy, Path("rustup"))
    _ = (HOME / ".cargo/env").write_text('export PATH="$HOME/.cargo/bin:$PATH"\n')
    (HOME / f".rustup/toolchains/stable-{TARGET}").mkdir(parents=True, exist_ok=True)


def install_claude() -> None:
    version = HOME / ".local/share/claude/versions/0.0.0"
    link(version, STANDIN)
    link(HOME / ".local/bin/claude", version)


def install_bun() -> None:
    link(HOME / ".bun/bin/bun", STANDIN)
    link(HOME / ".bun/bin/bunx", Path("bun"))


def install_grok() -> None:
    link(HOME / ".grok/bin/grok", STANDIN)
    link(HOME / ".local/bin/grok", HOME / ".grok/bin/grok")


def install_codex() -> None:
    program = HOME / ".codex/packages/standalone/current/bin/codex"
    link(program, STANDIN)
    link(HOME / ".local/bin/codex", program)


def install_muse() -> None:
    link(HOME / ".local/bin/muse", STANDIN)


def install_browse() -> None:
    link(HOME / ".local/bin/browse", STANDIN)


def install_opencode() -> None:
    link(HOME / ".opencode/bin/opencode", STANDIN)


def install_agy(arguments: list[str]) -> None:
    if not one_more(arguments, "--dir"):
        raise NoAnswerError
    link(Path(arguments[1]) / "agy", STANDIN)


INSTALLERS: dict[str, tuple[list[str], Callable[[], None]]] = {
    "install-browse": (["--no-setup"], install_browse),
    "install-bun": ([], install_bun),
    "install-claude": ([], install_claude),
    "install-codex": ([], install_codex),
    "install-grok": ([], install_grok),
    "install-homebrew": ([], install_homebrew),
    "install-muse": ([], install_muse),
    "install-opencode": (["--no-modify-path"], install_opencode),
    "install-rustup": (
        ["-y", "--no-modify-path", "--profile", "minimal"],
        install_rustup,
    ),
}
HANDLERS: dict[str, Callable[[list[str]], None]] = {
    "brew": brew,
    "codesign": codesign,
    "codex": codex,
    "curl": curl,
    "install-agy": install_agy,
    "gh": gh,
    "launchctl": launchctl,
    "spctl": spctl,
    "ssh": ssh,
    "uv": uv,
}


def answer(name: str, arguments: list[str]) -> None:
    if name in HANDLERS:
        HANDLERS[name](arguments)
    elif name in INSTALLERS and arguments == INSTALLERS[name][0]:
        INSTALLERS[name][1]()
    elif name == "rustup" or name in RUSTUP_PROXIES:
        rust(name, arguments)
    else:
        fixed(name, arguments)


def main() -> None:
    name = Path(sys.argv[0]).name
    arguments = sys.argv[1:]
    record("calls.log", " ".join([name, *arguments]))
    try:
        answer(name, arguments)
    except NoAnswerError:
        record("unanswered.log", " ".join([name, *arguments]))
        print(
            f"{name}: the offline Mac check has no answer for: {' '.join(arguments)}",
            file=sys.stderr,
        )
        sys.exit(CURL_NO_ANSWER if name == "curl" else NO_ANSWER)


if __name__ == "__main__":
    main()
