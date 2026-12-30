# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Fake Macs for the settings syncs' tests, so nothing reads or writes this one's settings."""

from __future__ import annotations

import atexit
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override
from unittest import mock
from urllib.parse import quote, unquote

REPOSITORY = Path(__file__).resolve().parents[2]
APPLE_PYTHON = "/usr/bin/python3"
DOMAIN = "com.example.app"
POWER_TABLE = {
    "*": {"-c sleep": "4", "-c displaysleep": "6", "-b displaysleep": "8"},
    "agent": {"-a disablesleep": "1"},
}
BROWSER_SETTING = "example_mode.enabled"
BYTECODE = tempfile.TemporaryDirectory()
_ = atexit.register(BYTECODE.cleanup)

FAKE_DEFAULTS = """#!/bin/bash
[[ $1 == -currentHost ]] && shift
case $1 in
  domains)
    shopt -s nullglob
    for path in "$LIVE"/*.plist; do
      name=${path##*/}
      domains+=${domains:+, }${name%.plist}
    done
    echo "$domains"
    ;;
  export)
    [[ $2 != "$UNREADABLE_DOMAIN" ]] || exit 1
    [[ -f $LIVE/$2.plist ]] || { echo '<plist version="1.0"><dict/></plist>'; exit 0; }
    exec cat "$LIVE/$2.plist"
    ;;
  *) exec defaults-changes "$@" ;;
esac
"""

FAKE_DEFAULTS_CHANGES = f"""#!{sys.executable}
import os, plistlib, sys
from pathlib import Path
live = Path(os.environ["LIVE"])
arguments = [argument for argument in sys.argv[1:] if argument != "-currentHost"]
command = arguments[0]
path = live / (arguments[1] + ".plist")
values = plistlib.loads(path.read_bytes()) if path.exists() else {{}}
if command == "write":
    _, _, key, kind, value = arguments
    if key in os.environ.get("REFUSE_WRITES", "").split():
        sys.exit(f"2026-12-16 17:16:28.840 defaults[{{os.getpid()}}:420473] Could not write domain {{arguments[1]}}; exiting")
    readers = {{"-bool": lambda text: text == "true", "-int": int, "-float": float, "-string": str}}
    if key not in os.environ.get("DROP_WRITES", "").split():
        values[key] = readers[kind](value)
    path.write_bytes(plistlib.dumps(values))
elif command == "import":
    imported = plistlib.loads(Path(arguments[2]).read_bytes())
    values.update({{key: value for key, value in imported.items() if key not in os.environ.get("DROP_WRITES", "").split()}})
    path.write_bytes(plistlib.dumps(values))
elif command == "delete":
    if arguments[2] in os.environ.get("REFUSE_WRITES", "").split():
        sys.exit("Could not delete " + arguments[2])
    values.pop(arguments[2], None)
    path.write_bytes(plistlib.dumps(values))
else:
    sys.exit(2)
"""

FAKE_OSASCRIPT = """#!/bin/bash
case $2 in
  *"make login item"* | *delete*) exec login-items-changes "$@" ;;
  *)
    [[ -f $LIVE/login-items ]] || : >"$LIVE/login-items"
    while IFS= read -r item || [[ -n $item ]]; do
      [[ -n $item ]] || continue
      name=${item##*/}
      printf '%s\\n%s\\n' "${name%.*}" "$item"
    done <"$LIVE/login-items"
    ;;
esac
"""

FAKE_LOGIN_ITEMS_CHANGES = f"""#!{sys.executable}
import os, re, sys
from pathlib import Path
live = Path(os.environ["LIVE"]) / "login-items"
script = sys.argv[2]
items = live.read_text().split() if live.exists() else []
if "make login item" in script:
    if os.environ.get("REFUSE_LOGIN_ITEMS"):
        sys.exit("refused")
    items.append(re.search('path:"([^"]+)"', script)[1])
else:
    if os.environ.get("REFUSE_LOGIN_ITEMS"):
        sys.exit("refused")
    items.remove(re.search('path is "([^"]+)"', script)[1])
live.write_text("\\n".join(items))
"""


FAKE_NIGHT_SHIFT = """#!/bin/bash
[[ $1 == read ]] || exec night-shift-changes "$@"
[[ -f $LIVE/night-shift.json ]] || { echo "not available" >&2; exit 1; }
cat "$LIVE/night-shift.json"
echo
"""

FAKE_NIGHT_SHIFT_CHANGES = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
state = Path(os.environ["LIVE"]) / "night-shift.json"
wanted = json.loads(sys.argv[2])
if wanted["mode"] == 1 and os.environ.get("NO_LOCATION"):
    current = json.loads(state.read_text())
    state.write_text(json.dumps({{**wanted, "mode": current["mode"]}}))
    print("Night Shift's Sunset to Sunrise needs Location Services", file=sys.stderr)
    sys.exit(3)
state.write_text(sys.argv[2])
"""

FAKE_PMSET = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
state = Path(os.environ["LIVE"]) / "power.json"
values = json.loads(state.read_text()) if state.exists() else {{}}
if sys.argv[1:] == ["-g", "custom"]:
    for title, scope in (("Battery Power:", "-b"), ("AC Power:", "-c")):
        print(title)
        for key, value in values.items():
            if key.startswith(scope + " "):
                print(f" {{key.split(' ', 1)[1]:<20}} {{value}}")
elif sys.argv[1:] == ["-g"]:
    print("System-wide power settings:")
    if values.get("-a disablesleep") == "1":
        print(" SleepDisabled\t\t1")
else:
    scope, setting, value = sys.argv[1:]
    if setting not in os.environ.get("DROP_WRITES", "").split():
        values[f"{{scope}} {{setting}}"] = value
    state.write_text(json.dumps(values))
"""

FAKE_DEFAULT_APPS = """#!/bin/bash
[[ $1 == set || -f $LIVE/com.apple.LaunchServices/com.apple.launchservices.secure.plist ]] && exec default-apps-handlers "$@"
echo "{}"
"""

FAKE_DEFAULT_APPS_HANDLERS = f"""#!{sys.executable}
import json, os, plistlib, sys
from pathlib import Path
live = Path(os.environ["LIVE"])
path = live / "com.apple.LaunchServices" / "com.apple.launchservices.secure.plist"
values = plistlib.loads(path.read_bytes()) if path.exists() else {{}}
handlers = values.get("LSHandlers", [])
if sys.argv[1:2] == ["set"]:
    _, key, app = sys.argv[1:]
    target = key.split(" ")[1]
    with (live / "asked").open("a") as asked:
        asked.write(key + "\\n")
    if target in os.environ.get("NOT_CONFIRMED", "").split():
        print("The user declined the change. (NSCocoaErrorDomain 3072)", file=sys.stderr)
        sys.exit(3)
    if target in os.environ.get("REFUSED", "").split():
        sys.exit("default-apps: no app on this Mac is " + app)
    changed = [target] + [later for pair in os.environ.get("CHANGES_WITH", "").split() for first, later in [pair.split(":")] if first == target]
    for name in changed:
        field = "LSHandlerContentType" if "." in name else "LSHandlerURLScheme"
        handlers = [handler for handler in handlers if handler.get(field) != name]
        handlers.append({{field: name, "LSHandlerRoleAll": app}})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({{**values, "LSHandlers": handlers}}))
    sys.exit()
roles = {{"all": "LSHandlerRoleAll", "viewer": "LSHandlerRoleViewer", "editor": "LSHandlerRoleEditor"}}
answers = {{}}
for key in sys.argv[1:]:
    kind, target, *role = key.split(" ")
    for handler in handlers:
        if kind == "scheme" and handler.get("LSHandlerURLScheme") == target:
            answers[key] = handler["LSHandlerRoleAll"]
        elif kind == "type" and handler.get("LSHandlerContentType") == target and roles[role[0]] in handler:
            answers[key] = handler[roles[role[0]]]
print(json.dumps(answers))
"""

FAKE_AGENT_LEDGER = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
with (Path(os.environ["LIVE"]) / "ledger").open("a") as ledger:
    ledger.write(json.dumps(sys.argv[1:]) + "\\n")
"""

FAKE_SWIFTC = """#!/bin/bash
source=${*: -1}
while [[ $1 != -o ]]; do shift; done
exec cp "${0%/*}/built-${source##*/}" "$2"
"""


@final
class Mac:
    def __init__(self, root: Path, host_name: str, role: str) -> None:
        self.repo = root / host_name / "repo"
        self.home = root / host_name / "home"
        self.live = root / host_name / "live"
        self.apps = root / "Applications"
        self.fakes = root / host_name / "fakes"
        for folder in (
            self.home,
            self.live,
            self.fakes,
            self.repo / "scripts/sync",
            self.repo / "scripts/bin",
        ):
            folder.mkdir(parents=True)
        setup = self.repo / "scripts/setup"
        for script in REPOSITORY.glob("scripts/sync/*.py"):
            shutil.copy(script, self.repo / "scripts/sync" / script.name)
        shutil.copy(
            REPOSITORY / "scripts/bin/machine-role.sh",
            self.repo / "scripts/bin/machine-role.sh",
        )
        ledger = self.repo / "scripts/bin/agent-ledger"
        ledger.write_text(FAKE_AGENT_LEDGER)
        ledger.chmod(0o755)
        (setup / "macos-defaults").mkdir(parents=True)
        for tool in REPOSITORY.glob("scripts/setup/*.swift"):
            shutil.copy(tool, setup / tool.name)
        temporary = root / host_name / "tmp"
        temporary.mkdir()
        (setup / "browser-local-state").mkdir()
        (setup / "macos-defaults.conf").write_text("# rules\n")
        power_lines = [
            f"{role} {key} {value}"
            for role, settings in POWER_TABLE.items()
            for key, value in settings.items()
        ]
        (setup / "power-settings.conf").write_text("\n".join(power_lines) + "\n")
        (setup / "browser-local-state.conf").write_text(BROWSER_SETTING + "\n")
        (setup / "machines.conf").write_text(f"{host_name} {role}\n")
        for name, body in (
            ("defaults", FAKE_DEFAULTS),
            ("defaults-changes", FAKE_DEFAULTS_CHANGES),
            ("osascript", FAKE_OSASCRIPT),
            ("login-items-changes", FAKE_LOGIN_ITEMS_CHANGES),
            ("night-shift-changes", FAKE_NIGHT_SHIFT_CHANGES),
            ("default-apps-handlers", FAKE_DEFAULT_APPS_HANDLERS),
            ("scutil", f"#!/bin/bash\necho {host_name}\n"),
            ("pgrep", "#!/bin/bash\nexit 1\n"),
            ("killall", '#!/bin/bash\ntouch "$LIVE/restarted"\n'),
            ("swiftc", FAKE_SWIFTC),
            ("built-default-apps.swift", FAKE_DEFAULT_APPS),
            ("built-night-shift.swift", FAKE_NIGHT_SHIFT),
            ("getconf", f"#!/bin/bash\necho {temporary}\n"),
            ("pmset", FAKE_PMSET),
            (
                "launchctl",
                '#!/bin/bash\n[[ $1 == managername ]] && echo "${SESSION_KIND:-Aqua}"\n',
            ),
            (
                "sudo",
                '#!/bin/bash\nif [[ $1 == -n ]]; then\n  [[ -z ${SUDO_ASKS:-} ]] || exit 1\n  shift\nfi\nexec "$@"\n',
            ),
        ):
            (self.fakes / name).write_text(body)
            (self.fakes / name).chmod(0o755)

    def sync(
        self,
        script: str = "sync-macos-defaults.py",
        *arguments: str,
        **environment: str,
    ) -> str:
        result = self.run_sync(script, *arguments, **environment)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout

    def failing_sync(self, *arguments: str, **environment: str) -> str:
        """Runs the defaults sync where a change does not land, and returns what it says about it."""
        result = self.run_sync("sync-macos-defaults.py", *arguments, **environment)
        if result.returncode != 1:
            raise AssertionError(
                f"expected exit status 1, got {result.returncode}: {result.stderr}"
            )
        return result.stderr

    def run_sync(
        self, script: str, *arguments: str, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [APPLE_PYTHON, str(self.repo / "scripts/sync" / script), *arguments],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={
                "PATH": f"{self.fakes}:/usr/bin:/bin",
                "HOME": str(self.home),
                "LIVE": str(self.live),
                "PYTHONPYCACHEPREFIX": BYTECODE.name,
                **environment,
            },
        )

    def set_live(self, domain: str, **values: object) -> None:
        (self.live / f"{domain}.plist").write_bytes(
            plistlib.dumps({**self.get_live(domain), **values})
        )

    def get_live(self, domain: str) -> dict[str, object]:
        path = self.live / f"{domain}.plist"
        return (
            cast("dict[str, object]", plistlib.loads(path.read_bytes()))
            if path.exists()
            else {}
        )

    def set_repo(self, domain: str, **values: str) -> None:
        entries = {
            key: {"type": "string", "value": value} for key, value in values.items()
        }
        path = self.repo / "scripts/setup/macos-defaults" / f"{domain}.json"
        path.write_text(json.dumps(entries, indent=2) + "\n")

    def get_repo(self, domain: str) -> dict[str, str]:
        path = self.repo / "scripts/setup/macos-defaults" / f"{domain}.json"
        entries = cast("dict[str, dict[str, str]]", json.loads(path.read_text()))
        return {key: entry["value"] for key, entry in entries.items()}

    def set_repo_login_items(self, *names: str) -> None:
        items = [{"name": name, "path": self.app(name)} for name in names]
        (self.repo / "scripts/setup/login-items.json").write_text(
            json.dumps(items, indent=2) + "\n"
        )

    def repo_login_items(self) -> list[str]:
        items = cast(
            "list[dict[str, str]]",
            json.loads((self.repo / "scripts/setup/login-items.json").read_text()),
        )
        return [item["name"] for item in items]

    def set_login_items(self, *names: str) -> None:
        (self.live / "login-items").write_text(
            "\n".join(self.app(name) for name in names)
        )

    def login_items(self) -> list[str]:
        return sorted(
            Path(item).stem for item in (self.live / "login-items").read_text().split()
        )

    def app(self, name: str) -> str:
        path = self.apps / f"{name}.app"
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def install(self, name: str, bundle_id: str) -> str:
        contents = self.home / "Applications" / f"{name}.app" / "Contents"
        contents.mkdir(parents=True, exist_ok=True)
        (contents / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id})
        )
        return str(contents.parent)

    def set_repo_file(self, name: str, value: object) -> None:
        (self.repo / "scripts/setup" / name).write_text(
            json.dumps(value, indent=2) + "\n"
        )

    def get_repo_file(self, name: str) -> object:
        return json.loads((self.repo / "scripts/setup" / name).read_text())

    def set_default_apps(self, **apps: str) -> None:
        """Keyed by URL scheme, or by file type when the name has a dot."""
        path = (
            self.live
            / "com.apple.LaunchServices"
            / "com.apple.launchservices.secure.plist"
        )
        path.parent.mkdir(exist_ok=True)
        handlers = [
            {
                "LSHandlerContentType" if "." in name else "LSHandlerURLScheme": name,
                "LSHandlerRoleAll": app,
            }
            for name, app in apps.items()
        ]
        path.write_bytes(plistlib.dumps({"LSHandlers": handlers}))

    def asked(self) -> list[str]:
        """The default app changes macOS asked the person at the Mac about."""
        path = self.live / "asked"
        return path.read_text().splitlines() if path.exists() else []

    def ledger(self) -> list[str]:
        """The evidence of each report filed to the agent ledger."""
        path = self.live / "ledger"
        reports = (
            [
                cast("list[str]", json.loads(line))
                for line in path.read_text().splitlines()
            ]
            if path.exists()
            else []
        )
        return [report[report.index("--evidence") + 1] for report in reports]

    def default_apps(self) -> dict[str, str]:
        path = (
            self.live
            / "com.apple.LaunchServices"
            / "com.apple.launchservices.secure.plist"
        )
        handlers = cast(
            "list[dict[str, str]]", plistlib.loads(path.read_bytes())["LSHandlers"]
        )
        found: dict[str, str] = {}
        for handler in handlers:
            target = (
                handler["LSHandlerURLScheme"]
                if "LSHandlerURLScheme" in handler
                else handler["LSHandlerContentType"]
            )
            found[target] = next(
                app for key, app in handler.items() if key.startswith("LSHandlerRole")
            )
        return found

    def set_dock(self, *paths: str) -> None:
        tiles = [
            {
                "tile-data": {"file-data": {"_CFURLString": f"file://{quote(path)}/"}},
                "tile-type": "file-tile",
            }
            for path in paths
        ]
        self.set_live("com.apple.dock", **{"persistent-apps": tiles})

    def dock(self) -> list[str]:
        tiles = cast(
            "list[dict[str, dict[str, dict[str, str]]]]",
            self.get_live("com.apple.dock")["persistent-apps"],
        )
        return [
            unquote(tile["tile-data"]["file-data"]["_CFURLString"])
            .removeprefix("file://")
            .rstrip("/")
            for tile in tiles
        ]

    def set_night_shift(self, **settings: object) -> None:
        (self.live / "night-shift.json").write_text(json.dumps(settings))

    def night_shift(self) -> object:
        return json.loads((self.live / "night-shift.json").read_text())

    def set_power(self, values: dict[str, str]) -> None:
        (self.live / "power.json").write_text(json.dumps(values))

    def power(self) -> dict[str, str]:
        return cast(
            "dict[str, str]", json.loads((self.live / "power.json").read_text())
        )

    def working_copy(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.repo)): path.read_bytes()
            for path in self.repo.rglob("*")
            if path.is_file()
        }

    def pull_from(self, other: Mac) -> None:
        """Takes the settings files the other Mac's syncs wrote, as the daily sync's pull does."""
        for path in (other.repo / "scripts/setup").rglob("*"):
            relative = path.relative_to(other.repo)
            if path.is_file() and path.suffix in {".json", ".plist"}:
                (self.repo / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(path, self.repo / relative)


class SettingsHome(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        super().setUpClass()
        home = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.enterClassContext(
            mock.patch.dict(
                os.environ,
                {"HOME": str(home), "DOTFILES_SYNC_WRITTEN": str(home / "written")},
            )
        )
        for name in ("scripts.sync.threeway", "threeway"):
            module = sys.modules.get(name)
            if module is not None and hasattr(module, "BASE_DIR"):
                cls.enterClassContext(
                    mock.patch.object(
                        module, "BASE_DIR", home / ".local/state/dotfiles-sync"
                    )
                )
                cls.enterClassContext(
                    mock.patch.object(
                        module, "LOG_PATH", home / "Library/Logs/dotfiles-sync.log"
                    )
                )


class SettingsTest(SettingsHome):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.laptop: Mac = Mac(root, "Laptop", "personal")
        self.host: Mac = Mac(root, "Host", "agent")
