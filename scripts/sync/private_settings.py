from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

import threeway
from settings_text import MISSING, patch_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

FILES = {
    "Discord": ("Library/Application Support/discord/settings.json", "Discord"),
    "Avec": ("Library/Application Support/Avec/device-prefs.json", "Avec"),
    "OpenCode": (".config/opencode/cli.json", "opencode"),
    "GrokBot": (".grokbot/settings.json", "Grok Bot"),
}
BOOLEANS = {
    "Hex": "labs.annotate_replay",
    "Discord": "enableHardwareAcceleration openH264Enabled",
    "Avec": "soundsEnabled muteAudioDuringDictation triageSwipeEnabled zenModeEnabled todoAgentNotificationsEnabled",
    "OpenCode": "animations session.scrollbar",
    "GrokBot": "botColorInChatEnabled autoUpdateWhenIdle",
    "com.meta.endo": "endo_show_menu_bar_item",
    "us.zoom.xos": "ZMInputTextViewAutomaticSpellingCorrectionEnabled ZMInputTextViewContinuousSpellCheckingEnabled ZMInputTextViewGrammarCheckingEnabled",
    "com.apple.dt.Xcode": "DVTTextShowInvisibleCharacters DVTTextEnablePredictiveCompletion IDEStringCatalogAutomaticCommentGenerationEnabled IBAppliesAutoResizingRulesWhileResizing",
    "com.apple.Notes": "ICChecklistAutoSortEnabledDefaultsKey",
    "com.apple.Safari": "ShowTabGroupFavoritesPreferenceKey ShowSidebarInTopSites",
    "com.apple.mail": "ShowBccHeader ShowCcHeader ShowReplyToHeader ShowPriorityControl MailShowFlags ShowComposeFormatInspectorBar WebContinuousSpellCheckingEnabled",
    "com.apple.TextEdit": "CheckSpellingAsYouTypeEnabledInRichTextOnly",
    "com.apple.FontBook": "showComputerFonts showUserFonts showPreferredLanguages showKeyboardLanguages showProviderManagedFonts",
    "com.apple.iCal": "CalendarSidebarShown",
    "com.apple.finder": "ShowSidebar",
}
CHOICES = {
    "Avec": {"themeMode": "system dark light"},
    "OpenCode": {
        "diffs.wrap": "word none",
        "session.sidebar": "auto hide",
        "session.thinking": "show hide",
    },
    "com.meta.endo": {
        "endo_layout_ambient": "hidden visible",
        "endo_vanilla_quick_invoke_binding": "optionSpace none",
    },
    "com.apple.finder": {
        "FXPreferredViewStyle": "icnv Nlsv clmv glyv",
        "FXPreferredSearchViewStyle": "icnv Nlsv clmv glyv",
    },
    "com.apple.Safari": {
        "SearchProviderShortName": "Google DuckDuckGo Bing Yahoo Ecosia"
    },
}
THEMES = Path(
    "/Applications/Xcode.app/Contents/SharedFrameworks/DVTUserInterfaceKit.framework/Versions/A/Resources/FontAndColorThemes"
)
THEME_KEYS = {"XCFontAndColorCurrentTheme", "XCFontAndColorCurrentDarkTheme"}
NUMBERS = {
    "com.apple.dt.Xcode": {"IDEFileExtensionDisplayMode": (0, 3)},
    "com.apple.ActivityMonitor": {"ShowCategory": (0, 200), "DisplayType": (0, 20)},
    "com.apple.MobileSMS": {"TextSize": (0, 72), "TextFontSize": (8, 72)},
    "com.apple.Preview": {"PVContactSheetThumbnailSize": (8, 1024)},
    "com.apple.Photos": {"photosGridPreferredIndividualItemsColumns": (1, 100)},
    "com.apple.AddressBook": {"ABTextSizeIncrement": (-10, 20)},
    "com.apple.QuickTimePlayerX": {"MGPreferredExportFormatOption": (0, 20)},
}
SHORTCUTS = {"com.zeitalabs.jottleai": "KeyboardShortcuts_recordNote"}
MONTHLY = frozenset(
    {
        "Discord",
        "com.apple.AddressBook",
        "com.apple.FontBook",
        "com.apple.MobileSMS",
        "com.apple.Notes",
        "com.apple.Photos",
        "com.apple.Preview",
        "com.apple.QuickTimePlayerX",
        "com.apple.Safari",
        "com.apple.TextEdit",
        "com.apple.mail",
    }
)
STORES = sorted(BOOLEANS.keys() | CHOICES.keys() | NUMBERS.keys() | SHORTCUTS.keys())


def names(store: str) -> set[str]:
    keys = (
        set(BOOLEANS.get(store, "").split())
        | set(NUMBERS.get(store, {}))
        | set(CHOICES.get(store, {}))
    )
    if store == "Hex":
        keys.add("capture.replay_hotkey")
    if store in SHORTCUTS:
        keys.add(SHORTCUTS[store])
    if store == "com.apple.dt.Xcode":
        keys.update(THEME_KEYS)
    return keys


def valid(store: str, key: str, value: object) -> bool:
    if store == "Hex" and key == "capture.replay_hotkey":
        return value is None or (
            isinstance(value, str)
            and re.fullmatch(
                r"(?i)(?:(?:cmd|command|shift|ctrl|control|alt|option|fn)\+){1,4}(?:[a-z0-9]|space|f[1-9]|f1[0-9])",
                value,
            )
            is not None
        )
    return valid_field(store, key, value)


def valid_field(store: str, key: str, value: object) -> bool:
    if key in BOOLEANS.get(store, "").split():
        return isinstance(value, bool)
    if key in NUMBERS.get(store, {}):
        low, high = NUMBERS[store][key]
        return (
            type(value) in (int, float)
            and isinstance(value, (float, int))
            and low <= value <= high
        )
    if not isinstance(value, str):
        return False
    if store == "com.apple.dt.Xcode" and key in THEME_KEYS:
        return value in {p.name for p in THEMES.glob("*.xccolortheme")}
    if key != SHORTCUTS.get(store):
        return value in CHOICES.get(store, {}).get(key, "").split()
    return valid_shortcut(value)


MAX_CODE = 127
MAX_MODIFIERS = 65535
STORE_ERRORS = (ValueError, OSError, IndexError, TypeError)


def valid_shortcut(value: str) -> bool:
    if (
        re.fullmatch(
            r'\s*\{\s*"(carbonKeyCode|carbonModifiers)"\s*:\s*\d{1,5}\s*,\s*"(carbonKeyCode|carbonModifiers)"\s*:\s*\d{1,5}\s*\}\s*',
            value,
        )
        is None
    ):
        return False
    try:
        shortcut = threeway.parse_json(value)
    except ValueError:
        return False
    if not isinstance(shortcut, dict) or set(shortcut) != {
        "carbonKeyCode",
        "carbonModifiers",
    }:
        return False
    code, mods = shortcut["carbonKeyCode"], shortcut["carbonModifiers"]
    return (
        type(code) is int
        and 0 <= code <= MAX_CODE
        and type(mods) is int
        and 0 <= mods <= MAX_MODIFIERS
    )


def selected(store: str, data: Mapping[str, object]) -> threeway.JSONObject:
    return {
        k: cast("threeway.JSONValue", v) for k, v in data.items() if valid(store, k, v)
    }


def plan(
    store: str,
    raw: Mapping[str, object],
    repo: threeway.JSONObject,
    base: threeway.Sides[threeway.JSONValue] | None,
) -> threeway.Sides[threeway.JSONValue]:
    if selected(store, repo) != repo:
        raise ValueError("Unsupported private setting")
    local = selected(store, raw)
    previous = threeway.Sides({}, {}) if base is None else base
    result = threeway.merge(
        previous,
        local,
        repo,
        can_remove=store != "Hex"
        and base is not None
        and all(k not in raw or k in local for k in previous.live),
    )
    for key in local.keys() | repo.keys():
        conflict = (
            key in local
            and key in repo
            and local[key] != repo[key]
            and (local[key] != previous.live.get(key, threeway.ABSENT))
            == (repo[key] != previous.repo.get(key, threeway.ABSENT))
        )
        if (
            conflict
            or (key in raw and key not in local)
            or (store == "Hex" and key not in local)
        ):
            if key in local:
                result.live[key] = local[key]
            else:
                result.live.pop(key, None)
            if key in repo:
                result.repo[key] = repo[key]
    return result


def busy(process: str) -> bool:
    if process != "opencode":
        return subprocess.run(["pgrep", "-xq", process], check=False).returncode != 1
    clients = subprocess.run(["pgrep", "-x", process], capture_output=True, check=False)
    service = subprocess.run(
        ["pgrep", "-f", r"^([^ ]*/)?opencode serve( |$)"],
        capture_output=True,
        check=False,
    )
    if clients.returncode not in (0, 1) or service.returncode not in (0, 1):
        return True
    return len(set(clients.stdout.split()) - set(service.stdout.split())) > 0


def fields(store: str, data: threeway.JSONObject) -> threeway.JSONObject:
    if store != "OpenCode":
        return data
    flat = dict(data)
    for group in ("session", "diffs"):
        nested = flat.pop(group, None)
        if isinstance(nested, dict):
            flat.update({f"{group}.{key}": value for key, value in nested.items()})
        elif nested is not None:
            raise ValueError("Invalid OpenCode group")
    return flat


def can_create(store: str) -> bool:
    return (
        store == "OpenCode"
        and (Path.home() / ".config/opencode").is_dir()
        and not any(
            (Path.home() / path).exists()
            for path in [".config/opencode/tui.json", ".local/state/opencode/kv.json"]
        )
    )


def patch(
    store: str,
    raw: Mapping[str, object],
    updates: threeway.JSONObject,
    removals: list[str],
) -> bool:
    source, process = FILES[store]
    path = Path.home() / source
    if busy(process):
        return False
    before = threeway.contents(path)
    text_before = "{}" if before is None and can_create(store) else path.read_text()
    changes: dict[str, object] = {**updates, **dict.fromkeys(removals, MISSING)}
    target = {k: v for k, v in raw.items() if k not in removals} | updates
    edits = {
        (tuple(key.split(".")) if store == "OpenCode" else (key,)): value
        for key, value in changes.items()
    }
    text = patch_json(text_before, edits)
    if text is None:
        raise ValueError("Unsafe file update")
    for data, expected in [(text_before, raw), (text, target)]:
        doc = threeway.parse_json(data)
        if not isinstance(doc, dict) or fields(store, doc) != expected:
            raise ValueError("Unexpected fields")
    threeway.replace_file(path, before, text.encode())
    if path.read_bytes() != text.encode():
        raise ValueError("File readback failed")
    return True


def snapshot(
    store: str, read: Callable[[str], Mapping[str, object] | None]
) -> Mapping[str, object] | None:
    if store not in FILES:
        return read(store)
    path = Path.home() / FILES[store][0]
    if path.is_symlink():
        return None
    if not path.exists() and can_create(store):
        return {}
    data = threeway.read_json_object(path)
    return fields(store, data) if data is not None else None


def read_shared(path: Path) -> threeway.JSONObject:
    if path.is_symlink():
        raise ValueError("Settings file is a link")
    existing = threeway.read_json_object(path)
    if existing is None and path.exists():
        raise ValueError("Not an object")
    return {} if existing is None else existing


def wait_for_close(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(str(int(time.time())))


def report_changes(
    store: str, updates: threeway.JSONObject, removals: list[str]
) -> None:
    if store in MONTHLY:
        for key in updates:
            print(f"{store}  applied  {key}")
        for key in removals:
            print(f"{store}  removed  {key}")
    threeway.log_applied("private", store, dict.fromkeys(updates, "updated"), removals)


def apply_defaults(
    store: str,
    read: Callable[[str], Mapping[str, object] | None],
    write: Callable[[str, str, object], str | None],
    local: threeway.JSONObject,
    wanted: threeway.JSONObject,
) -> bool:
    updates, removals = threeway.changes(local, wanted)
    for index, key in enumerate([*updates, *removals]):
        refusal = write(store, key, updates.get(key))
        if index == 0 and refusal == "could not read preferences" and len(local) == 0:
            return False
        if refusal is not None:
            raise ValueError("Default refused")
    after = read(store)
    if after is None or selected(store, after) != wanted:
        raise ValueError("Default readback failed")
    return True


def sync_store(
    store: str,
    folder: Path,
    read: Callable[[str], Mapping[str, object] | None],
    write: Callable[[str, str, object], str | None],
) -> str:
    path = folder / f"{store}.json"
    repo = read_shared(path)
    raw = snapshot(store, read)
    if raw is None:
        return "file missing or linked" if store in FILES else "defaults export failed"
    name = f"private/{store}"
    if len(raw) == 0 and (threeway.base_path(name).exists() or len(repo) == 0):
        return "empty or protected domain"
    local = selected(store, raw)
    targets = plan(store, raw, repo, threeway.load_base(name))
    updates, removals = threeway.changes(local, targets.live)
    waiting = threeway.BASE_DIR / "waiting" / store
    if len(updates) + len(removals) > 0:
        if store in FILES:
            if not patch(store, raw, updates, removals):
                wait_for_close(waiting)
                return "waiting for app to close"
        else:
            landed = apply_defaults(store, read, write, local, targets.live)
            if not landed:
                return "empty or protected domain"
        report_changes(store, updates, removals)
    waiting.unlink(missing_ok=True)
    if targets.repo != repo:
        folder.mkdir(parents=True, exist_ok=True)
        threeway.write_json(path, targets.repo, sort_keys=True)
    threeway.save_base(name, targets)
    return store_status(targets)


def store_status(targets: threeway.Sides[threeway.JSONValue]) -> str:
    if targets.live != targets.repo:
        return "different choices retained"
    return "matched" if len(targets.live) > 0 else "no approved keys present"


def local_stores(manifest: Path) -> set[str]:
    result: set[str] = set()
    if manifest.is_file():
        for line in manifest.read_text().splitlines():
            if not line.startswith("local "):
                continue
            _, scope, keys, _reason = line.split(maxsplit=3)
            role, _, domain = scope.partition("/")
            if (
                domain != ""
                and role == threeway.machine_role()
                and names(domain) == set(keys.split(","))
            ):
                result.add(domain)
    return result


def sync(
    read: Callable[[str], Mapping[str, object] | None],
    write: Callable[[str, str, object], str | None],
    installed: frozenset[str],
    *,
    monthly: bool = False,
) -> list[str]:
    repo = Path.home() / "Code/dotfiles-private"
    if (
        repo.is_symlink()
        or (repo / "settings").is_symlink()
        or not (repo / ".git").is_dir()
        or threeway.takes_only()
    ):
        return []
    failed = []
    reasons: dict[str, str] = {}
    local = local_stores(
        Path(__file__).resolve().parents[1] / "setup/app-settings.conf"
    )
    for store in STORES:
        if store == "Hex" or (store in MONTHLY) != monthly:
            continue
        if store in local:
            reasons[store] = "kept local by role"
            continue
        if (
            store not in FILES
            and store not in installed
            and store != "com.apple.finder"
        ):
            reasons[store] = "app not found"
            continue
        try:
            reasons[store] = sync_store(store, repo / "settings", read, write)
            if monthly and reasons[store] in {
                "empty or protected domain",
                "defaults export failed",
            }:
                shared = read_shared(repo / "settings" / f"{store}.json")
                for key in sorted(names(store) & shared.keys()):
                    print(f"{store}  {reasons[store]}  {key}")
        except STORE_ERRORS as error:
            reasons[store] = type(error).__name__
            failed.append(f"{store}: private settings pending ({type(error).__name__})")
    status = threeway.base_path("monthly-status" if monthly else "private-status")
    status.parent.mkdir(parents=True, exist_ok=True)
    threeway.write_json(status, reasons, sort_keys=True)
    return failed
