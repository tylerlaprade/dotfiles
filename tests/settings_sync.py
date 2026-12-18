# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the settings syncs on fake Macs, so nothing reads or writes this one's settings."""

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
from urllib.parse import quote, unquote

REPOSITORY = Path(__file__).resolve().parents[1]
APPLE_PYTHON = "/usr/bin/python3"
DOMAIN = "com.example.app"
POWER_TABLE = {"*": {"-c sleep": "4", "-c displaysleep": "6", "-b displaysleep": "8"}, "agent": {"-a disablesleep": "1"}}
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
    [[ -f $LIVE/$2.plist ]] || exit 1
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
    name = re.search('name is "([^"]+)"', script)[1]
    items = [item for item in items if Path(item).stem != name]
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
        for folder in (self.home, self.live, self.fakes, self.repo / "scripts/sync", self.repo / "scripts/bin"):
            folder.mkdir(parents=True)
        setup = self.repo / "scripts/setup"
        for script in REPOSITORY.glob("scripts/sync/*.py"):
            shutil.copy(script, self.repo / "scripts/sync" / script.name)
        shutil.copy(REPOSITORY / "scripts/bin/machine-role.sh", self.repo / "scripts/bin/machine-role.sh")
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
        power_lines = [f"{role} {key} {value}" for role, settings in POWER_TABLE.items() for key, value in settings.items()]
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
            ("killall", "#!/bin/bash\nexit 0\n"),
            ("swiftc", FAKE_SWIFTC),
            ("built-default-apps.swift", FAKE_DEFAULT_APPS),
            ("built-night-shift.swift", FAKE_NIGHT_SHIFT),
            ("getconf", f"#!/bin/bash\necho {temporary}\n"),
            ("pmset", FAKE_PMSET),
            ("launchctl", '#!/bin/bash\n[[ $1 == managername ]] && echo "${SESSION_KIND:-Aqua}"\n'),
            ("sudo", '#!/bin/bash\nif [[ $1 == -n ]]; then\n  [[ -z ${SUDO_ASKS:-} ]] || exit 1\n  shift\nfi\nexec "$@"\n'),
        ):
            (self.fakes / name).write_text(body)
            (self.fakes / name).chmod(0o755)

    def sync(self, script: str = "sync-macos-defaults.py", *arguments: str, **environment: str) -> str:
        result = self.run_sync(script, *arguments, **environment)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout

    def failing_sync(self, *arguments: str, **environment: str) -> str:
        """Runs the defaults sync where a change does not land, and returns what it says about it."""
        result = self.run_sync("sync-macos-defaults.py", *arguments, **environment)
        if result.returncode != 1:
            raise AssertionError(f"expected exit status 1, got {result.returncode}: {result.stderr}")
        return result.stderr

    def run_sync(self, script: str, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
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
        (self.live / f"{domain}.plist").write_bytes(plistlib.dumps({**self.get_live(domain), **values}))

    def get_live(self, domain: str) -> dict[str, object]:
        path = self.live / f"{domain}.plist"
        return cast("dict[str, object]", plistlib.loads(path.read_bytes())) if path.exists() else {}

    def set_repo(self, domain: str, **values: str) -> None:
        entries = {key: {"type": "string", "value": value} for key, value in values.items()}
        path = self.repo / "scripts/setup/macos-defaults" / f"{domain}.json"
        path.write_text(json.dumps(entries, indent=2) + "\n")

    def get_repo(self, domain: str) -> dict[str, str]:
        path = self.repo / "scripts/setup/macos-defaults" / f"{domain}.json"
        entries = cast("dict[str, dict[str, str]]", json.loads(path.read_text()))
        return {key: entry["value"] for key, entry in entries.items()}

    def set_repo_login_items(self, *names: str) -> None:
        items = [{"name": name, "path": self.app(name)} for name in names]
        (self.repo / "scripts/setup/login-items.json").write_text(json.dumps(items, indent=2) + "\n")

    def repo_login_items(self) -> list[str]:
        items = cast("list[dict[str, str]]", json.loads((self.repo / "scripts/setup/login-items.json").read_text()))
        return [item["name"] for item in items]

    def set_login_items(self, *names: str) -> None:
        (self.live / "login-items").write_text("\n".join(self.app(name) for name in names))

    def login_items(self) -> list[str]:
        return sorted(Path(item).stem for item in (self.live / "login-items").read_text().split())

    def app(self, name: str) -> str:
        path = self.apps / f"{name}.app"
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def install(self, name: str, bundle_id: str) -> str:
        contents = self.home / "Applications" / f"{name}.app" / "Contents"
        contents.mkdir(parents=True, exist_ok=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle_id}))
        return str(contents.parent)

    def set_repo_file(self, name: str, value: object) -> None:
        (self.repo / "scripts/setup" / name).write_text(json.dumps(value, indent=2) + "\n")

    def get_repo_file(self, name: str) -> object:
        return json.loads((self.repo / "scripts/setup" / name).read_text())

    def set_default_apps(self, **apps: str) -> None:
        """Keyed by URL scheme, or by file type when the name has a dot."""
        path = self.live / "com.apple.LaunchServices" / "com.apple.launchservices.secure.plist"
        path.parent.mkdir(exist_ok=True)
        handlers = [{"LSHandlerContentType" if "." in name else "LSHandlerURLScheme": name, "LSHandlerRoleAll": app} for name, app in apps.items()]
        path.write_bytes(plistlib.dumps({"LSHandlers": handlers}))

    def asked(self) -> list[str]:
        """The default app changes macOS asked the person at the Mac about."""
        path = self.live / "asked"
        return path.read_text().splitlines() if path.exists() else []

    def ledger(self) -> list[str]:
        """The evidence of each report filed to the agent ledger."""
        path = self.live / "ledger"
        reports = [cast("list[str]", json.loads(line)) for line in path.read_text().splitlines()] if path.exists() else []
        return [report[report.index("--evidence") + 1] for report in reports]

    def default_apps(self) -> dict[str, str]:
        path = self.live / "com.apple.LaunchServices" / "com.apple.launchservices.secure.plist"
        handlers = cast("list[dict[str, str]]", plistlib.loads(path.read_bytes())["LSHandlers"])
        found: dict[str, str] = {}
        for handler in handlers:
            target = handler["LSHandlerURLScheme"] if "LSHandlerURLScheme" in handler else handler["LSHandlerContentType"]
            found[target] = next(app for key, app in handler.items() if key.startswith("LSHandlerRole"))
        return found

    def set_dock(self, *paths: str) -> None:
        tiles = [{"tile-data": {"file-data": {"_CFURLString": f"file://{quote(path)}/"}}, "tile-type": "file-tile"} for path in paths]
        self.set_live("com.apple.dock", **{"persistent-apps": tiles})

    def dock(self) -> list[str]:
        tiles = cast("list[dict[str, dict[str, dict[str, str]]]]", self.get_live("com.apple.dock")["persistent-apps"])
        return [unquote(tile["tile-data"]["file-data"]["_CFURLString"]).removeprefix("file://").rstrip("/") for tile in tiles]

    def set_night_shift(self, **settings: object) -> None:
        (self.live / "night-shift.json").write_text(json.dumps(settings))

    def night_shift(self) -> object:
        return json.loads((self.live / "night-shift.json").read_text())

    def set_power(self, values: dict[str, str]) -> None:
        (self.live / "power.json").write_text(json.dumps(values))

    def power(self) -> dict[str, str]:
        return cast("dict[str, str]", json.loads((self.live / "power.json").read_text()))

    def working_copy(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.repo)): path.read_bytes() for path in self.repo.rglob("*") if path.is_file()}

    def pull_from(self, other: Mac) -> None:
        """Takes the settings files the other Mac's syncs wrote, as the daily sync's pull does."""
        for path in (other.repo / "scripts/setup").rglob("*"):
            relative = path.relative_to(other.repo)
            if path.is_file() and path.suffix in {".json", ".plist"}:
                (self.repo / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(path, self.repo / relative)


class SettingsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.laptop: Mac = Mac(root, "Laptop", "personal")
        self.host: Mac = Mac(root, "Host", "agent")


@final
class CiRunnerTest(SettingsTest):
    """A CI runner, which machines.conf marks with ci after its role: it is no Mac of Tyler's."""

    @override
    def setUp(self) -> None:
        super().setUp()
        machines = self.host.repo / "scripts/setup/machines.conf"
        _ = machines.write_text(machines.read_text().rstrip("\n") + "   ci\n")
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="light", size="12", extra="runner")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items("Tailscale")

    def test_it_takes_the_repos_settings_and_carries_none_of_its_own(self) -> None:
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18", "extra": "runner"})
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.working_copy(), before)
        self.host.set_live(DOMAIN, extra="drifted", size="12")
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18", "extra": "drifted"})
        self.assertEqual(self.host.working_copy(), before)


@final
class NewMacTest(SettingsTest):
    """A Mac's first run, with no recorded base."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="light", size="12")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items()

    def test_it_takes_every_repo_value(self) -> None:
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.assertEqual(self.host.working_copy(), before)

    def test_the_settings_only_it_has_reach_the_repo(self) -> None:
        self.host.set_live(DOMAIN, extra="local")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_login_items("Tailscale")
        self.host.sync()
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18", "extra": "local"})
        self.assertEqual(self.host.get_repo("com.example.other"), {"theme": "light"})
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.repo_login_items(), ["Rex", "Tailscale"])

    def test_adopt_puts_back_every_repo_value(self) -> None:
        self.host.sync()
        self.host.set_live(DOMAIN, size="14")
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--adopt")
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})
        self.assertEqual(self.host.working_copy(), before)

    def test_a_key_the_repo_starts_carrying_lands_over_its_own_value(self) -> None:
        conf = self.host.repo / "scripts/setup/macos-defaults.conf"
        conf.write_text(f"{DOMAIN} !font\n")
        self.host.set_live(DOMAIN, font="Menlo")
        self.host.sync()
        conf.write_text("# rules\n")
        self.host.set_repo(DOMAIN, theme="dark", size="18", font="Mono")
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18", "font": "Mono"})
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18", "font": "Mono"})

    def test_a_login_item_lands_once_its_app_is_installed(self) -> None:
        later = str(self.host.apps / "Later.app")
        items = [{"name": "Rex", "path": self.host.app("Rex")}, {"name": "Later", "path": later}]
        (self.host.repo / "scripts/setup/login-items.json").write_text(json.dumps(items))
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.assertEqual(self.host.repo_login_items(), ["Rex", "Later"])
        self.host.app("Later")
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Later", "Rex"])

    def test_an_app_it_lacks_is_left_alone(self) -> None:
        self.host.set_repo("com.example.laptop", theme="dark")
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live("com.example.laptop"), {})
        self.assertEqual(self.host.working_copy(), before)

    def test_an_app_with_only_bookkeeping_keys_takes_every_repo_value(self) -> None:
        self.host.set_repo("com.example.fresh", theme="dark")
        self.host.set_live("com.example.fresh", authToken="kept")
        self.host.sync()
        self.assertEqual(self.host.get_live("com.example.fresh"), {"authToken": "kept", "theme": "dark"})

    def test_an_installed_app_takes_its_settings_before_its_first_launch(self) -> None:
        self.host.install("Fresh", "com.example.fresh")
        self.host.set_repo("com.example.fresh", theme="dark")
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.get_live("com.example.fresh"), {"theme": "dark"})
        self.assertEqual(self.host.working_copy(), before)

    def test_apps_are_read_only_when_the_repo_has_settings_for_one_this_mac_may_lack(self) -> None:
        info = Path(self.host.install("Blocks whoever reads it", "com.example.blocks")) / "Contents/Info.plist"
        info.unlink()
        os.mkfifo(info)
        self.host.sync()

    def test_a_dry_run_previews_only_login_items_it_can_add(self) -> None:
        missing = str(self.host.apps / "Missing.app")
        items = [{"name": "Rex", "path": self.host.app("Rex")}, {"name": "Missing", "path": missing}]
        (self.host.repo / "scripts/setup/login-items.json").write_text(json.dumps(items))
        output = self.host.sync("sync-macos-defaults.py", "--dry-run")
        self.assertIn("would add login item Rex", output)
        self.assertNotIn("Missing", output)

    def test_a_refused_login_item_change_is_named_and_retried(self) -> None:
        self.assertIn("login item Rex: not added: refused", self.host.failing_sync(REFUSE_LOGIN_ITEMS="1"))
        self.assertEqual(self.host.login_items(), [])
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.set_repo_login_items("Chrome")
        self.assertIn("login item Rex: not removed: refused", self.host.failing_sync(REFUSE_LOGIN_ITEMS="1"))
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome"])

    def test_a_write_that_does_not_stick_is_named_and_retried(self) -> None:
        said = self.host.failing_sync(DROP_WRITES="size")
        self.assertIn(f'{DOMAIN} size: wrote "18", reads back "12"', said)
        self.assertNotIn("theme", said)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12"})
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})

    def test_a_refused_write_is_named_and_retried(self) -> None:
        said = self.host.failing_sync(REFUSE_WRITES="theme")
        self.assertIn(f"{DOMAIN} theme: defaults refused it: Could not write domain {DOMAIN}", said)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "light", "size": "18"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})

    def test_identical_defaults_refusals_have_identical_ledger_evidence(self) -> None:
        first = self.host.failing_sync(REFUSE_WRITES="theme")
        second = self.host.failing_sync(REFUSE_WRITES="theme")
        self.assertEqual(first, second)
        self.assertNotIn("defaults[", first)

    def test_watcher_defers_a_refused_write_until_the_daily_run(self) -> None:
        first = self.host.failing_sync("--watch-run", REFUSE_WRITES="theme")
        self.host.set_repo(DOMAIN, theme="dark", size="20")
        self.assertEqual(self.host.failing_sync("--watch-run"), first)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "light", "size": "20"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "20"})

    def test_watcher_attempts_and_reports_a_new_refusal(self) -> None:
        first = self.host.failing_sync("--watch-run", REFUSE_WRITES="theme")
        self.host.set_repo(DOMAIN, theme="gray", size="20")
        changed = self.host.failing_sync("--watch-run", REFUSE_WRITES="size")
        self.assertNotEqual(first, changed)
        self.assertIn(f"{DOMAIN} size: defaults refused it:", changed)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "gray", "size": "18"})

    def test_a_value_adopt_could_not_write_is_retried(self) -> None:
        self.host.failing_sync("--adopt", DROP_WRITES="size")
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "18"})


@final
class TwoMacsTest(SettingsTest):
    """Both Macs synced once, each carrying its changes to the other through the repo."""

    @override
    def setUp(self) -> None:
        super().setUp()
        for mac in (self.laptop, self.host):
            mac.set_repo(DOMAIN, theme="dark", size="18")
            mac.set_live(DOMAIN, theme="dark", size="18")
            mac.set_repo_login_items("Rex")
            mac.set_login_items("Rex")
            mac.sync()

    def test_a_change_on_either_mac_reaches_the_other(self) -> None:
        self.host.set_live(DOMAIN, size="14", extra="new")
        self.host.sync()
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "14", "extra": "new"})
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live(DOMAIN), {"theme": "dark", "size": "14", "extra": "new"})
        self.laptop.set_live(DOMAIN, theme="solarized")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "solarized", "size": "14", "extra": "new"})
        self.assertEqual(self.host.ledger(), [])

    def test_when_both_change_a_setting_the_newer_change_wins_on_both(self) -> None:
        self.laptop.set_live(DOMAIN, size="14")
        self.laptop.sync()
        self.host.set_live(DOMAIN, size="16")
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        for mac in (self.laptop, self.host):
            self.assertEqual(mac.get_live(DOMAIN), {"theme": "dark", "size": "16"})
            self.assertEqual(mac.get_repo(DOMAIN), {"theme": "dark", "size": "16"})

    def test_a_setting_removed_on_one_mac_is_removed_on_the_other(self) -> None:
        values = self.laptop.get_live(DOMAIN)
        del values["size"]
        (self.laptop.live / f"{DOMAIN}.plist").write_bytes(plistlib.dumps(values))
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo(DOMAIN), {"theme": "dark"})
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark"})

    def test_an_app_gone_from_one_mac_removes_none_of_its_settings(self) -> None:
        for mac in (self.laptop, self.host):
            mac.set_repo("com.example.editor", font="Mono")
            mac.set_live("com.example.editor", font="Mono")
            mac.sync()
        (self.host.live / "com.example.editor.plist").unlink()
        self.host.sync()
        self.assertEqual(self.host.get_repo("com.example.editor"), {"font": "Mono"})
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live("com.example.editor"), {"font": "Mono"})

    def test_a_key_only_the_other_macs_system_keeps_is_not_removed(self) -> None:
        self.laptop.set_live(DOMAIN, newer_only="on")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.assertIn(f"{DOMAIN} newer_only: wrote", self.host.failing_sync(DROP_WRITES="newer_only"))
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18", "newer_only": "on"})
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live(DOMAIN), {"theme": "dark", "size": "18", "newer_only": "on"})

    def test_a_removal_that_does_not_land_is_named_and_retried(self) -> None:
        self.host.set_repo(DOMAIN, theme="dark")
        self.assertIn(f"{DOMAIN} size: defaults refused to remove it: Could not delete size", self.host.failing_sync(REFUSE_WRITES="size"))
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark"})
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark"})

    def test_a_value_it_cannot_carry_is_not_a_removal(self) -> None:
        self.host.set_live(DOMAIN, size="2026-12-04T10:00:00")
        self.host.sync()
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18"})

    def test_login_items_carry_both_ways(self) -> None:
        self.host.set_login_items("Rex", "Chrome")
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Chrome", "Rex"])
        self.laptop.set_login_items("Chrome")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome"])

    def test_a_binary_value_changed_on_either_mac_reaches_the_other(self) -> None:
        self.laptop.set_live(DOMAIN, blob={"data": b"laptop"})
        self.laptop.sync()
        exported = self.laptop.repo / f"scripts/setup/macos-plists/{DOMAIN}.blob.plist"
        self.assertEqual(cast("dict[str, object]", plistlib.loads(exported.read_bytes())), {"blob": {"data": b"laptop"}})
        entries = cast("dict[str, object]", json.loads((self.laptop.repo / f"scripts/setup/macos-defaults/{DOMAIN}.json").read_text()))
        self.assertEqual(entries["blob"], {"type": "plist-file", "file": f"macos-plists/{DOMAIN}.blob.plist"})
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN)["blob"], {"data": b"laptop"})
        self.host.set_live(DOMAIN, blob={"data": b"host"})
        self.host.sync()
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_live(DOMAIN)["blob"], {"data": b"host"})

    def test_discord_login_belongs_to_the_personal_mac(self) -> None:
        self.laptop.set_login_items("Discord", "Rex")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Rex"])
        self.host.set_login_items("Discord", "Chrome", "Rex")
        self.host.sync()
        self.assertEqual(self.host.login_items(), ["Chrome", "Rex"])
        self.laptop.pull_from(self.host)
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Chrome", "Discord", "Rex"])
        self.laptop.set_login_items("Chrome", "Rex")
        self.laptop.sync()
        self.host.pull_from(self.laptop)
        self.host.set_login_items("Discord", "Chrome", "Rex")
        self.host.sync()
        self.assertEqual(self.host.repo_login_items(), ["Chrome", "Rex"])
        self.assertEqual(self.host.login_items(), ["Chrome", "Rex"])

    def test_hex_starts_only_through_its_launch_agent(self) -> None:
        self.host.set_login_items("Rex", "Hex")
        self.host.sync()
        self.assertEqual(self.host.repo_login_items(), ["Rex"])
        self.laptop.set_repo_login_items("Rex", "Hex")
        self.laptop.sync()
        self.assertEqual(self.laptop.login_items(), ["Rex"])
        job = cast("dict[str, object]", plistlib.loads((REPOSITORY / "LaunchAgents/com.tylerlaprade.hex.plist").read_bytes()))
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(
            job["ProgramArguments"],
            ["/usr/bin/open", "-g", "-a", "/Applications/Hex.app", "--env", "HEX_RETAIN_DICTATION_AUDIO=5", "--args", "app", "--hidden"],
        )

    def test_a_login_item_whose_app_is_gone_is_left_out(self) -> None:
        (self.laptop.live / "login-items").write_text(f"{self.laptop.app('Rex')}\n{self.laptop.apps / 'Gone.app'}")
        said = self.laptop.sync()
        self.assertIn("login item Gone: its app", said)
        self.assertEqual(self.laptop.repo_login_items(), ["Rex"])

    def test_an_app_with_only_bookkeeping_keys_starts_no_repo_file(self) -> None:
        self.laptop.set_live("com.example.fresh", authToken="kept")
        self.laptop.sync()
        self.assertFalse((self.laptop.repo / "scripts/setup/macos-defaults/com.example.fresh.json").exists())

    def test_a_timestamp_on_apples_own_clock_starts_no_repo_file(self) -> None:
        self.laptop.set_live("com.example.store", SKPurchaseIntentUpdatesLastChecked=818302975.985501)
        self.laptop.sync()
        self.assertFalse((self.laptop.repo / "scripts/setup/macos-defaults/com.example.store.json").exists())

    def test_a_dry_run_lists_what_would_reach_the_repo_and_writes_nothing(self) -> None:
        self.host.set_live(DOMAIN, size="14")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_login_items("Rex", "Chrome")
        before = self.host.working_copy()
        said = self.host.sync("sync-macos-defaults.py", "--dry-run")
        self.assertIn(f'would carry {DOMAIN} size = "14" to the repo', said)
        self.assertIn('would carry com.example.other theme = "light" to the repo', said)
        self.assertIn("would carry login item", said)
        self.assertEqual(self.host.working_copy(), before)
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "14"})


@final
class SeedTest(SettingsTest):
    """A Mac whose own settings were kept apart from the repo, seeded once before its first two-way run."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.host.set_repo(DOMAIN, theme="dark", size="18")
        self.host.set_live(DOMAIN, theme="dark", size="12", own="kept")
        self.host.set_live("com.example.other", theme="light")
        self.host.set_repo_login_items("Rex")
        self.host.set_login_items("Rex", "Tailscale")
        self.before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--seed")

    def test_the_seed_changes_neither_side(self) -> None:
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12", "own": "kept"})
        self.assertEqual(self.host.working_copy(), self.before)

    def test_differences_from_before_the_seed_stay_as_they_are(self) -> None:
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "12", "own": "kept"})
        self.assertEqual(self.host.login_items(), ["Rex", "Tailscale"])
        self.assertEqual(self.host.working_copy(), self.before)

    def test_a_change_made_here_after_the_seed_reaches_the_repo(self) -> None:
        self.host.set_live(DOMAIN, own="changed")
        self.host.sync()
        self.assertEqual(self.host.get_repo(DOMAIN), {"theme": "dark", "size": "18", "own": "changed"})
        self.assertFalse((self.host.repo / "scripts/setup/macos-defaults/com.example.other.json").exists())

    def test_a_change_from_the_other_mac_after_the_seed_lands(self) -> None:
        self.host.set_repo(DOMAIN, theme="dark", size="20")
        self.host.sync()
        self.assertEqual(self.host.get_live(DOMAIN), {"theme": "dark", "size": "20", "own": "kept"})


@final
class DesktopTest(SettingsTest):
    def pending_browser(self) -> None:
        self.host.install("Brave Browser", "com.brave.Browser")
        self.host.set_default_apps(http="com.apple.safari")
        self.host.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser"})

    def test_a_mac_lists_the_default_apps_that_wait_and_asks_nothing(self) -> None:
        self.pending_browser()
        before = self.host.working_copy()
        said = self.host.sync()
        self.assertIn("needs you: Default app changes wait for you to confirm them: http links open with com.brave.browser instead of com.apple.safari", said)
        self.assertIn("--confirm-default-apps", said)
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.working_copy(), before)

    def test_what_waits_reaches_the_ledger_once(self) -> None:
        self.pending_browser()
        self.host.sync()
        self.host.sync()
        self.assertEqual(len(self.host.ledger()), 1)
        self.host.install("Mailer", "com.example.Mailer")
        self.host.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser", "scheme mailto": "com.example.mailer"})
        self.host.sync()
        reports = self.host.ledger()
        self.assertEqual(len(reports), 2)
        self.assertIn("mailto links open with com.example.mailer", reports[1])
        self.assertNotIn("http links", reports[1])

    def test_confirming_makes_each_change_that_waits_for_an_installed_app(self) -> None:
        self.pending_browser()
        self.host.set_default_apps(http="com.apple.safari", mailto="com.apple.mail")
        self.host.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser", "scheme mailto": "com.example.mailer"})
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser", "mailto": "com.apple.mail"})
        self.host.install("Mailer", "com.example.Mailer")
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser", "mailto": "com.example.mailer"})
        self.assertEqual(self.host.asked(), ["scheme http", "scheme mailto"])
        self.assertNotIn("needs you", self.host.sync())
        self.assertEqual(self.host.working_copy(), before)

    def test_a_dismissed_change_waits_and_is_offered_again(self) -> None:
        self.pending_browser()
        self.host.sync()
        said = self.host.sync("sync-macos-defaults.py", "--confirm-default-apps", NOT_CONFIRMED="http")
        self.assertIn("default app for scheme http: not confirmed, so it waits to be offered again: The user declined", said)
        self.assertIn("needs you: Default app changes wait for you to confirm them: http links", said)
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})
        self.host.sync()
        self.assertEqual(len(self.host.ledger()), 2)
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.asked(), ["scheme http", "scheme http"])
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser"})

    def test_a_browser_is_asked_about_before_the_types_it_brings(self) -> None:
        self.pending_browser()
        self.host.set_default_apps(http="com.apple.safari", **{"public.html": "com.apple.safari"})
        self.host.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser", "type public.html all": "com.brave.browser"})
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps", CHANGES_WITH="http:public.html")
        self.assertEqual(self.host.asked(), ["scheme http"])
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser", "public.html": "com.brave.browser"})

    def test_a_change_macos_refuses_is_named_and_still_waits(self) -> None:
        self.host.install("Editor", "com.example.Editor")
        self.host.set_repo_file("default-apps.json", {"scheme editor": "com.example.editor"})
        said = self.host.failing_sync("--confirm-default-apps", REFUSED="editor")
        self.assertIn("default app for scheme editor: com.example.editor: default-apps: no app on this Mac is com.example.editor", said)
        self.assertIn("editor links open with com.example.editor instead of no app", self.host.sync())

    def test_confirming_waits_for_a_session_in_the_desktop(self) -> None:
        self.pending_browser()
        said = self.host.failing_sync("--confirm-default-apps", SESSION_KIND="Background")
        self.assertIn("default apps: 1 wait for a terminal in this Mac's desktop session", said)
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.default_apps(), {"http": "com.apple.safari"})

    def test_the_types_macos_derives_are_left_alone(self) -> None:
        self.host.install("Brave Browser", "com.brave.Browser")
        self.host.set_default_apps(http="com.brave.browser")
        self.host.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser", "type com.apple.default-app.web-browser all": "com.brave.browser"})
        before = self.host.working_copy()
        self.host.sync("sync-macos-defaults.py", "--confirm-default-apps")
        self.assertEqual(self.host.default_apps(), {"http": "com.brave.browser"})
        self.assertEqual(self.host.asked(), [])
        self.assertEqual(self.host.working_copy(), before)

    def test_a_mac_carries_only_the_default_apps_listed(self) -> None:
        self.laptop.install("Safari", "com.apple.Safari")
        self.laptop.install("Brave Browser", "com.brave.Browser")
        self.laptop.set_default_apps(http="com.apple.safari")
        self.laptop.set_repo_file("default-apps.json", {"scheme http": "com.apple.safari"})
        self.laptop.sync()
        self.laptop.set_default_apps(http="com.brave.browser", steam="com.valvesoftware.steam", **{"public.url": "com.google.chrome"})
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo_file("default-apps.json"), {"scheme http": "com.brave.browser"})

    def test_macos_falling_back_from_an_app_this_mac_lacks_reaches_no_repo(self) -> None:
        self.laptop.install("Mail", "com.apple.mail")
        self.laptop.set_default_apps(mailto="com.example.mailer")
        self.laptop.set_repo_file("default-apps.json", {"scheme mailto": "com.example.mailer"})
        self.laptop.sync()
        self.laptop.set_default_apps(mailto="com.apple.mail")
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo_file("default-apps.json"), {"scheme mailto": "com.example.mailer"})

    def test_a_change_the_person_dismissed_stays_in_the_repo_and_waits(self) -> None:
        self.laptop.install("Safari", "com.apple.Safari")
        self.laptop.install("Brave Browser", "com.brave.Browser")
        self.laptop.set_default_apps(http="com.apple.safari")
        self.laptop.set_repo_file("default-apps.json", {"scheme http": "com.apple.safari"})
        self.laptop.sync()
        self.laptop.set_repo_file("default-apps.json", {"scheme http": "com.brave.browser"})
        self.laptop.sync("sync-macos-defaults.py", "--confirm-default-apps", NOT_CONFIRMED="http")
        self.assertEqual(self.laptop.get_repo_file("default-apps.json"), {"scheme http": "com.brave.browser"})
        self.assertIn("http links open with com.brave.browser instead of com.apple.safari", self.laptop.sync())

    def test_a_mac_takes_the_dock_apps_it_has_and_keeps_the_others_in_the_repo(self) -> None:
        notes = self.host.app("Notes")
        later = str(self.host.apps / "Later.app")
        self.host.set_dock(self.host.app("Safari"))
        self.host.set_repo_file("dock.json", {"persistent-apps": [notes, later], "persistent-others": []})
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])
        safari = self.host.app("Safari")
        self.host.set_dock(safari, notes)
        self.host.sync()
        self.assertEqual(self.host.get_repo_file("dock.json"), {"persistent-apps": [safari, notes, later], "persistent-others": []})
        self.host.app("Later")
        self.host.sync()
        self.assertEqual(self.host.dock(), [safari, notes, later])
        self.assertNotEqual(self.host.working_copy(), before)

    def test_a_dock_that_does_not_stick_is_named_and_retried(self) -> None:
        notes = self.host.app("Notes")
        safari = self.host.app("Safari")
        self.host.set_dock(safari)
        self.host.set_repo_file("dock.json", {"persistent-apps": [notes], "persistent-others": []})
        self.assertIn("the Dock's persistent-apps: wrote", self.host.failing_sync(DROP_WRITES="persistent-apps"))
        self.assertEqual(self.host.dock(), [safari])
        self.host.sync()
        self.assertEqual(self.host.dock(), [notes])

    def test_its_dock_reaches_the_repo(self) -> None:
        notes = self.laptop.app("Notes")
        self.laptop.set_dock(notes)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo_file("dock.json"), {"persistent-apps": [notes], "persistent-others": []})

    def test_sunset_to_sunrise_without_location_services_is_a_step_for_the_person(self) -> None:
        sunset = {"from": "20:00", "mode": 1, "strength": 0.2, "to": "06:30"}
        self.host.set_repo_file("night-shift.json", sunset)
        self.host.set_night_shift(**{**sunset, "mode": 2, "strength": 0.5})
        said = self.host.sync(NO_LOCATION="1")
        self.assertIn("needs you: Night Shift's Sunset to Sunrise needs Location Services", said)
        self.assertEqual(self.host.night_shift(), {**sunset, "mode": 2})
        self.host.sync()
        self.assertEqual(self.host.night_shift(), sunset)

    def test_night_shift_carries_both_ways(self) -> None:
        schedule = {"from": "20:00", "mode": 2, "strength": 0.2, "to": "06:30"}
        self.laptop.set_night_shift(**schedule)
        self.laptop.sync()
        self.assertEqual(self.laptop.get_repo_file("night-shift.json"), schedule)
        self.host.set_repo_file("night-shift.json", schedule)
        self.host.set_night_shift(**{**schedule, "mode": 0})
        before = self.host.working_copy()
        self.host.sync()
        self.assertEqual(self.host.night_shift(), schedule)
        self.assertEqual(self.host.working_copy(), before)
        self.host.set_night_shift(**{**schedule, "strength": 0.5})
        self.host.sync()
        self.assertEqual(self.host.get_repo_file("night-shift.json"), {**schedule, "strength": 0.5})


@final
class PowerTest(SettingsTest):
    def test_each_mac_takes_its_roles_power_settings_and_keeps_its_own_changes(self) -> None:
        shared = POWER_TABLE["*"]
        no_settings: dict[str, str] = {}
        for mac, role_settings in ((self.host, POWER_TABLE["agent"]), (self.laptop, no_settings)):
            with self.subTest(mac.home.parent.name):
                mac.set_power({"-c sleep": "1", "-c displaysleep": "2", "-b displaysleep": "3"})
                mac.sync("sync-power.py")
                self.assertEqual(mac.power(), {**shared, **role_settings})
                mac.set_power({**mac.power(), "-c displaysleep": "20"})
                mac.sync("sync-power.py")
                self.assertEqual(mac.power(), {**shared, **role_settings, "-c displaysleep": "20"})

    def test_a_mac_without_a_battery_skips_its_settings(self) -> None:
        self.host.set_power({"-c sleep": "1", "-c displaysleep": "2"})
        self.host.sync("sync-power.py")
        role_settings = {**POWER_TABLE["*"], **POWER_TABLE["agent"]}
        self.assertEqual(self.host.power(), {key: value for key, value in role_settings.items() if not key.startswith("-b")})

    def test_the_daily_sync_leaves_power_alone(self) -> None:
        self.host.set_power({"-c sleep": "1"})
        self.host.sync()
        self.assertEqual(self.host.power(), {"-c sleep": "1"})

    def test_power_settings_tyler_leaves_for_later_wait_for_the_next_run(self) -> None:
        needs_you = self.host.repo / "scripts/bin/needs-you.sh"
        needs_you.write_text('#!/bin/bash\n[[ $1 == --where ]] && { echo tab; exit 0; }\nexit 75\n')
        needs_you.chmod(0o755)
        before = {"-c sleep": "1", "-c displaysleep": "2", "-b displaysleep": "3"}
        self.host.set_power(before)
        result = self.host.run_sync("sync-power.py", SUDO_ASKS="1")
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertIn("you closed the tab that asked for sudo; the next run asks again", result.stderr)
        self.assertEqual(self.host.power(), before)
        self.host.sync("sync-power.py")
        self.assertEqual(self.host.power(), {**POWER_TABLE["*"], **POWER_TABLE["agent"]})

    def test_a_power_setting_that_does_not_stick_is_named_and_retried(self) -> None:
        self.host.set_power(POWER_TABLE["*"])
        result = self.host.run_sync("sync-power.py", DROP_WRITES="disablesleep")
        self.assertEqual(result.returncode, 1)
        self.assertIn("power setting -a disablesleep: wrote 1, reads back 0", result.stderr)
        self.host.sync("sync-power.py")
        self.assertEqual(self.host.power()["-a disablesleep"], "1")


@final
class BrowserTest(SettingsTest):
    def write_chrome(self, mac: Mac, *, saver: bool) -> Path:
        path = mac.home / "Library/Application Support/Google/Chrome/Local State"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"example_mode": {"enabled": saver}}))
        return path

    def read_chrome(self, path: Path) -> object:
        state = cast("dict[str, dict[str, object]]", json.loads(path.read_text()))
        return state["example_mode"]["enabled"]

    def test_a_browser_setting_changed_on_either_mac_reaches_the_other(self) -> None:
        self.write_chrome(self.laptop, saver=False)
        self.laptop.sync("sync-browser-local-state.py")
        exported = self.laptop.repo / "scripts/setup/browser-local-state/chrome.json"
        self.assertEqual(cast("dict[str, object]", json.loads(exported.read_text())), {BROWSER_SETTING: False})

        self.host.pull_from(self.laptop)
        path = self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(self.read_chrome(path), False)

        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.laptop.pull_from(self.host)
        self.laptop.sync("sync-browser-local-state.py")
        self.assertEqual(self.read_chrome(self.laptop.home / "Library/Application Support/Google/Chrome/Local State"), True)
        self.assertEqual(self.host.ledger(), [])

    def test_a_mac_starts_the_browser_file(self) -> None:
        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        exported = self.host.repo / "scripts/setup/browser-local-state/chrome.json"
        self.assertEqual(cast("dict[str, object]", json.loads(exported.read_text())), {BROWSER_SETTING: True})

    def test_a_seeded_mac_keeps_a_setting_it_lacks_until_it_sets_one(self) -> None:
        repo_file = self.host.repo / "scripts/setup/browser-local-state/chrome.json"
        repo_file.write_text(json.dumps({BROWSER_SETTING: False}))
        path = self.host.home / "Library/Application Support/Google/Chrome/Local State"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        self.host.sync("sync-browser-local-state.py", "--seed")
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(cast("object", json.loads(path.read_text())), {})
        self.write_chrome(self.host, saver=True)
        self.host.sync("sync-browser-local-state.py")
        self.assertEqual(cast("dict[str, object]", json.loads(repo_file.read_text())), {BROWSER_SETTING: True})


if __name__ == "__main__":
    unittest.main()
