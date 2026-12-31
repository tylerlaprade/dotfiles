#!/opt/homebrew/bin/python3
from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

LABEL = "com.tylerlaprade.full-screen"
SCRIPTS = Path(__file__).resolve().parents[1]
SOURCES = (SCRIPTS / "FullScreen.swift", SCRIPTS / "FullScreenMain.swift")
APP = Path.home() / "Applications/Full Screen.app"
BINARY = Path("Contents/MacOS/FullScreen")
INFO = Path("Contents/Info.plist")
JOB = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def bundle_info() -> dict[str, object]:
    return {
        "CFBundleIdentifier": LABEL,
        "CFBundleName": "Full Screen",
        "CFBundleDisplayName": "Full Screen",
        "CFBundleExecutable": BINARY.name,
        "CFBundlePackageType": "APPL",
        "CFBundleVersion": "1",
        "LSUIElement": True,
        "FullScreenSource": hashlib.sha256(
            b"".join(source.read_bytes() for source in SOURCES)
        ).hexdigest(),
    }


def verify(app: Path) -> bool:
    result = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", app], check=False
    )
    return result.returncode == 0


def build(app: Path) -> bool:
    wanted = bundle_info()
    if app.exists():
        current = cast("dict[str, object]", plistlib.loads((app / INFO).read_bytes()))
        if (
            current.get("CFBundleIdentifier") != LABEL
            or "FullScreenSource" not in current
        ):
            sys.exit(f"Another application already occupies {app}")
        if current == wanted and os.access(app / BINARY, os.X_OK) and verify(app):
            return False
    app.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=app.parent) as directory:
        bundle = Path(directory) / app.name
        executable = bundle / BINARY
        executable.parent.mkdir(parents=True)
        _ = (bundle / INFO).write_bytes(plistlib.dumps(wanted))
        subprocess.run(
            [
                "/usr/bin/swiftc",
                "-j",
                "1",
                "-warnings-as-errors",
                "-O",
                "-parse-as-library",
                *SOURCES,
                "-o",
                executable,
            ],
            check=True,
        )
        subprocess.run(
            ["/usr/bin/codesign", "--sign", "Developer ID Application", bundle],
            check=True,
        )
        if not verify(bundle):
            sys.exit(f"Invalid signature on {bundle}")
        previous = Path(directory) / "previous"
        if app.exists():
            _ = app.rename(previous)
        try:
            _ = bundle.rename(app)
        except OSError:
            if previous.exists():
                _ = previous.rename(app)
            raise
    return True


def authorized(app: Path) -> bool:
    if not (app / BINARY).is_file():
        sys.exit(f"Missing {app}. Run {__file__} stage first.")
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "status"
        result = subprocess.run(
            ["/usr/bin/open", "-Wng", "--stdout", output, app, "--args", "check"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        status = output.read_text().strip() if output.is_file() else ""
    match status:
        case "authorized":
            return True
        case "denied":
            return False
        case _:
            sys.exit(f"{app} did not report Accessibility status. {result.stderr}")


def activate(*, changed: bool) -> None:
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    plist = plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [str(APP / BINARY), "watch"],
            "RunAtLoad": True,
            "StandardErrorPath": str(Path.home() / "Library/Logs/full-screen.log"),
        }
    )
    if JOB.exists() and JOB.read_bytes() != plist:
        sys.exit(f"Unexpected launch agent at {JOB}")
    if not JOB.exists():
        JOB.parent.mkdir(parents=True, exist_ok=True)
        _ = JOB.write_bytes(plist)
    loaded = subprocess.run(
        ["launchctl", "print", service], capture_output=True, text=True, check=False
    )
    if loaded.returncode != 0:
        subprocess.run(["launchctl", "bootstrap", domain, JOB], check=True)
    elif changed or "state = running" not in loaded.stdout:
        subprocess.run(["launchctl", "kickstart", "-k", service], check=True)


def main(action: str) -> int:
    if action == "upgrade" and not JOB.exists():
        return 0
    changed = False
    if action in {"stage", "upgrade"}:
        changed = build(APP)
        print(f"{'Built' if changed else 'Current'} {APP}")
        if action == "stage":
            return 0
    if not authorized(APP):
        print(f"Allow {APP} in System Settings > Privacy & Security > Accessibility.")
        return os.EX_NOPERM
    print(f"Accessibility enabled for {APP}")
    if action != "check":
        activate(changed=changed)
    return 0


class Options(argparse.Namespace):
    action: str


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    _ = parser.add_argument("action", choices=("stage", "check", "activate", "upgrade"))
    sys.exit(main(parser.parse_args(namespace=Options()).action))
