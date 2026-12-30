#!/opt/homebrew/bin/python3 -I
import getpass
import os
import shlex
import subprocess
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "sync"))
from history_backup import CLOUD, KEYCHAIN, enable_downloads

COPY = """
ObjC.import("AppKit");
function run() {
    const data = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
    const key = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding)).trim();
    if (!/^[0-9a-f]{64}$/.test(key)) throw Error("No backup password available");
    const board = $.NSPasteboard.generalPasteboard;
    const item = $.NSPasteboardItem.alloc.init;
    if (!item.setStringForType("", "org.nspasteboard.ConcealedType") ||
        !item.setStringForType(key, $.NSPasteboardTypeString)) throw Error("Cannot mark clipboard as concealed");
    board.prepareForNewContentsWithOptions($.NSPasteboardContentsCurrentHostOnly);
    if (!board.writeObjects($.NSArray.arrayWithObject(item))) throw Error("Cannot copy backup password");
    const written = board.changeCount;
    const note = $("Paste into Passwords now. This copy expires in 60 seconds.\\n");
    $.NSFileHandle.fileHandleWithStandardError.writeData(note.dataUsingEncoding($.NSUTF8StringEncoding));
    $.NSThread.sleepForTimeInterval(60);
    if (board.changeCount === written) board.clearContents;
}
"""


def copy_key() -> None:
    key = subprocess.check_output(shlex.split(KEYCHAIN))
    subprocess.run(
        ["osascript", "-l", "JavaScript", "-e", COPY],
        input=key,
        start_new_session=True,
        check=True,
    )


def check_key() -> None:
    if not sys.stdin.isatty():
        raise SystemExit("Run in an interactive terminal for a hidden password prompt.")
    enable_downloads()
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("RESTIC_")
    }
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass(
            "Paste the password from Passwords and press Return: "
        )
    result = subprocess.run(
        [
            "restic",
            "--no-lock",
            "--no-cache",
            "--password-file=/dev/stdin",
            "-r",
            str(CLOUD),
            "cat",
            "config",
        ],
        env=env,
        input=(password + "\n").encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit("That password didn't unlock the iCloud backup.")
    print("The saved password unlocked the iCloud backup.")


if __name__ == "__main__":
    match [Path(sys.argv[0]).name, *sys.argv[1:]]:
        case ["copy-backup-key"]:
            copy_key()
        case ["check-backup-key"]:
            check_key()
        case _:
            raise SystemExit(
                "Use copy-backup-key or check-backup-key without arguments."
            )
