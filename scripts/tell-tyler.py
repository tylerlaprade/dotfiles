#!/opt/homebrew/bin/python3
"""Usage: tell-tyler "<title>" "<message>"

Posts a macOS notification on the Mac Tyler is using and returns once it is posted. The Mac is the one with the
shorter keyboard and mouse idle time, HIDIdleTime in ioreg's IOHIDSystem, among this Mac and each other Rex host. A
Mac that cannot be asked is passed over. The agent Mac sits closed in a room, so its alert is silent; the others
play the default sound.

terminal-notifier gives the alerts one app identity in System Settings > Notifications. Set that app's alert style
to Alerts once and every alert stays until dismissed. Clicking an alert does nothing. Exits 1 when no Mac posts it.
terminal-notifier refuses a value that starts with a bracket, a dash or a quote, and drops one leading backslash from
any value, so each value is sent with one.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)

import hosts
import mac_in_use

NOTIFIER = "/opt/homebrew/bin/terminal-notifier"
QUIET_ROLE = "agent"


def post_command(mac: mac_in_use.Mac, title: str, message: str) -> list[str]:
    command = [NOTIFIER, "-title", f"\\{title}", "-message", f"\\{message}"]
    if mac_in_use.role_of(mac.probe.host_name) != QUIET_ROLE:
        command += ["-sound", "default"]
    return command


def post(mac: mac_in_use.Mac, title: str, message: str) -> None:
    command = post_command(mac, title, message)
    _ = (
        mac_in_use.run_here(command)
        if mac.remote_host is None
        else mac_in_use.run_there(mac.remote_host, command)
    )


def main() -> int:
    match sys.argv[1:]:
        case [title, message]:
            pass
        case _:
            sys.exit(__doc__)
    try:
        post(mac_in_use.in_use(mac_in_use.survey().macs), title, message)
    except hosts.HostError as error:
        sys.exit(f"tell-tyler: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
