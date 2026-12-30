# Restore a conversation locally

The Pro holds one encrypted repository for both Macs. Each Mac uses its own login Keychain to unlock it. Run these commands in one terminal. On the Air, set the Keychain command first and then follow the iCloud recovery instructions below. The local repository path in the first example applies to the Pro.

```sh
umask 077
export RESTIC_PASSWORD_COMMAND='/usr/bin/security find-generic-password -a tyler -s com.tylerlaprade.agent-history.restic -w'
export RESTIC_REPOSITORY="$HOME/.local/state/history-restic/history"
restic --no-cache snapshots
```

The `pro` and `air` tags identify each Mac’s history. The `legacy-pro` and `legacy-air` tags identify the unmodified contents of the earlier backups. The `mirror-air` tag identifies the initial Recall mirror. Use a snapshot ID to select the right version. The newest snapshot across all tags may cover different files. A transcript can refer to attachments, tool results or subagent logs. To recover those together, use the snapshot restore below with the session's parent directory as the `--include` path. For a Claude project, include its directory in `.claude/projects` so you get the JSONL file and the companion directory.

## Read directly from iCloud on the Air

For a single conversation, let macOS fetch the files restic reads. Set the Keychain command above, then use this read-only shell function. It calls the same download policy as the monthly check. It can run without the Pro.

```sh
cloud_history() {
  PYTHONPATH="$HOME/.local/share/dotfiles/current/scripts/sync" python3 -c '
import os, sys
from history_backup import CLOUD, enable_downloads
enable_downloads()
os.execvp("restic", ["restic", "--no-lock", "--no-cache", "-r", str(CLOUD), *sys.argv[1:]])
' "$@"
}
cloud_history snapshots
```

Use `cloud_history` in place of `restic --no-cache` for the find and dump commands below. When finished, choose Remove Download on the Agent History folder in Finder.

## Open one transcript

Search by session ID or name. Choose the exact path and snapshot ID from the results. For an older version select an earlier snapshot that contains the same path.

```sh
restic --no-cache find '*SESSION-ID*'
snapshot='SNAPSHOT-ID'
file='/EXACT/PATH/FROM/FIND.jsonl'
folder=$(mktemp -d "$HOME/.local/state/recovered.XXXXXXXX")
restic --no-cache dump "$snapshot" "$file" > "$folder/${file##*/}" &&
  "$HOME/.codex/skills/recall/scripts/read_session.py" "$folder/${file##*/}"
```

For a file ending in `.jsonl.zst`, keep both suffixes. For a Markdown copy from Recall's gone folder, open the restored Markdown file directly. A downloaded transcript can contain family information and credentials. Keep the recovery directory private.

## Recover a snapshot

Check free space first. Restore to a new folder outside the live histories and Recall's mirror. Select each additional snapshot separately, including the earlier backups when needed. Avoid combining paths until distinct versions have been compared.

```sh
restic --no-cache check --read-data
restic --no-cache stats "$snapshot"
df -h "$HOME"
folder=$(mktemp -d "$HOME/.local/state/recovered.XXXXXXXX")
restic --no-cache restore "$snapshot" --target "$folder" --verify
```

The working sessions and Recall's search index stay in their normal locations. Recall does not index the restic repositories. A failed copy should be retried with the original repository and Keychain item intact. Never initialize a new repository over a backup.

## Recover from iCloud Drive

In Finder, select iCloud Drive → Agent History and choose Download Now. Wait for the download to finish, then copy the encrypted repository to a new local directory. Keep the login Keychain. The repository's encrypted key records are useless without its password. To recover after losing both Macs, save the password separately before the loss. Run `copy-backup-key` and paste into a new entry in Passwords within 60 seconds. Then run `check-backup-key` and paste the value from that saved entry at its hidden prompt. The check reads the iCloud backup and ignores saved restic credentials. Never put the password in iCloud Drive, shell arguments or chat.

```sh
cloud="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Agent History"
folder=$(mktemp -d "$HOME/.local/state/history-recovery.XXXXXXXX")
df -h "$HOME"
rsync --archive "$cloud/" "$folder/" &&
  mkdir -p "$folder/locks" &&
  export RESTIC_REPOSITORY="$folder" &&
  restic --no-cache check --read-data &&
  restic --no-cache snapshots
```

If rsync reports an unavailable item, wait for iCloud Drive to fetch it and repeat the transfer into the same local directory. Only use that local copy after the entire check succeeds. If the Keychain is unavailable, unset `RESTIC_PASSWORD_COMMAND` and enter the recovery password at restic's prompt. Do not put it on a command line.

After recovery, use Finder's Remove Download on the Agent History folder to return local iCloud files to placeholders. Deleting files from that folder removes them on other devices too.
