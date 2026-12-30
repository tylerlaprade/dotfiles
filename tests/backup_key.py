from __future__ import annotations

import secrets
import subprocess
import sys
import unittest
from typing import cast
from unittest.mock import patch

from scripts import backup_key


@unittest.skipUnless(sys.platform == "darwin", "macOS private pasteboard")
class BackupKeyTest(unittest.TestCase):
    def test_concealed_item_expires_without_clearing_the_next_copy(self) -> None:
        for replace in (True, False):
            with self.subTest(replace=replace):
                other = (
                    'board.clearContents;board.setStringForType("other", $.NSPasteboardTypeString);'
                    if replace
                    else ""
                )
                expected = (
                    'if (ObjC.unwrap(board.stringForType($.NSPasteboardTypeString)) !== "other") throw Error("later copy lost");'
                    if replace
                    else 'if (board.types.containsObject($.NSPasteboardTypeString)) throw Error("still resident");'
                )
                script = backup_key.COPY.replace(
                    "$.NSPasteboard.generalPasteboard",
                    "$.NSPasteboard.pasteboardWithUniqueName",
                ).replace(
                    "$.NSThread.sleepForTimeInterval(60);",
                    """
                    if (!board.types.containsObject("org.nspasteboard.ConcealedType")) throw Error("not concealed");
                    if (ObjC.unwrap(board.stringForType($.NSPasteboardTypeString)) !== key) throw Error("mismatch");
                    """
                    + other,
                )
                self.assertNotIn("generalPasteboard", script)
                self.assertNotIn("sleepForTimeInterval", script)
                script = script.rsplit("}", 1)[0] + expected + "board.releaseGlobally;}"
                key = secrets.token_hex(32).encode()
                done = subprocess.run(
                    ["osascript", "-l", "JavaScript", "-e", script],
                    input=key,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(done.stdout, b"")
                self.assertNotIn(key, done.stderr)

    def test_verification_cannot_use_saved_credentials(self) -> None:
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(backup_key, "enable_downloads"),
            patch.dict(backup_key.os.environ, {"RESTIC_PASSWORD_COMMAND": "automatic"}),
            patch.object(backup_key.getpass, "getpass", return_value="sample"),
            patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
            ) as run,
        ):
            backup_key.check_key()
            self.assertFalse(
                any(
                    k.startswith("RESTIC_")
                    for k in cast("dict[str,str]", run.call_args.kwargs["env"])
                )
            )
            self.assertEqual(
                cast("int", run.call_args.kwargs["stdout"]), subprocess.DEVNULL
            )

    def test_wrong_password_is_a_single_line(self) -> None:
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(backup_key, "enable_downloads"),
            patch.object(backup_key.getpass, "getpass", return_value="sample"),
            patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 12)
            ),
            self.assertRaises(SystemExit) as error,
        ):
            backup_key.check_key()
        self.assertEqual(
            str(error.exception), "That password didn't unlock the iCloud backup."
        )
