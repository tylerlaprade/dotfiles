# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Reads the sshd settings install.sh installs on a Mac with Remote Login on, as macOS's sshd applies them."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final

REPOSITORY = Path(__file__).resolve().parents[1]
KEY_ONLY = REPOSITORY / "scripts/setup/sshd-key-only.conf"
MACOS_OPTIONS = "UsePAM yes\n"


def effective_settings(config: str) -> dict[str, str]:
    with tempfile.TemporaryDirectory() as folder:
        host_key = Path(folder) / "host_key"
        _ = subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)],
            check=True,
        )
        config_file = Path(folder) / "sshd_config"
        _ = config_file.write_text(f"{config}{MACOS_OPTIONS}HostKey {host_key}\n")
        shown = subprocess.run(
            ["/usr/sbin/sshd", "-T", "-f", str(config_file)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    settings: dict[str, str] = {}
    for line in shown.splitlines():
        keyword, _, value = line.partition(" ")
        settings[keyword.lower()] = value
    return settings


@final
class SshdKeyOnlyTest(unittest.TestCase):
    def test_remote_login_refuses_passwords_and_takes_keys(self) -> None:
        settings = effective_settings(f"Include {KEY_ONLY}\n")
        self.assertEqual(settings["passwordauthentication"], "no")
        self.assertEqual(settings["kbdinteractiveauthentication"], "no")
        self.assertEqual(settings["pubkeyauthentication"], "yes")

    def test_without_it_macos_takes_passwords(self) -> None:
        settings = effective_settings("")
        self.assertEqual(settings["passwordauthentication"], "yes")
        self.assertEqual(settings["kbdinteractiveauthentication"], "yes")


if __name__ == "__main__":
    unittest.main()
