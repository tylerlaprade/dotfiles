#!/bin/bash
# Usage: carry-keys-and-settings.sh [user@other-mac]
# Carries this Mac's keys and settings to another Mac: straight over Remote Login
# when given the other Mac, otherwise in an encrypted archive. restore.sh puts
# them in place there. Projects, documents and session history stay on this Mac.
set -e

other_mac="${1:-}"
BACKUP_DIR="$HOME/Desktop/machine-backup"
ARCHIVE="$HOME/Desktop/machine-backup.zip"

RSYNC=/opt/homebrew/bin/rsync
rsync_options=(-aX --no-D --mkpath)
destination="$BACKUP_DIR"

require_rsync() {
  local mac=$1 version=$2 major minor patch
  if [[ $version =~ ^rsync[[:space:]]+version[[:space:]]+([0-9]+)\.([0-9]+)\.([0-9]+)[[:space:]] ]]; then
    major=${BASH_REMATCH[1]}
    minor=${BASH_REMATCH[2]}
    patch=${BASH_REMATCH[3]}
    if ((major > 3 || (major == 3 && (minor > 5 || (minor == 5 && patch >= 3))))); then
      return
    fi
  fi
  echo "  ✗ $mac needs rsync 3.5.3 or newer. Older versions can hide failed writes when a file disappears. Run brew upgrade rsync on $mac." >&2
  exit 1
}

copy() {
  local status=0
  "$RSYNC" "${rsync_options[@]}" "$@" || status=$?
  if [[ $status -eq 24 ]]; then
    echo "    (files that disappeared during the copy were skipped)"
  elif [[ $status -ne 0 ]]; then
    exit "$status"
  fi
}

carry() {
  local source="$1" name="$2"
  shift 2
  echo "  ~/${source#"$HOME"/}"
  if [[ -e "$source" && ! -r "$source" ]]; then
    echo "    (not readable, skipping)"
  elif [[ -d "$source" ]]; then
    copy "$@" "$source/" "$destination/$name/"
  elif [[ -e "$source" ]]; then
    copy "$@" "$source" "$destination/$name"
  else
    echo "    (not found, skipping)"
  fi
}

login_keychain="$HOME/Library/Keychains/login.keychain-db"

# The private keys of the signing identities exist only in the keychain, and
# macOS asks for the login password before it lets each one out.
carry_signing_identities() {
  local listing identities passphrase certificates authority
  echo "  Signing identities in the login keychain"
  listing=$(security find-identity -v -p codesigning "$login_keychain")
  identities=$(sed -nE 's/^ +[0-9]+\) [0-9A-F]+ "(.*)"$/\1/p' <<<"$listing")
  if [[ -z "$identities" ]]; then
    echo "    (none, skipping)"
    return
  fi
  echo "    ${identities//$'\n'/$'\n'    }"
  mkdir -p "$BACKUP_DIR/signing"
  passphrase=$(/usr/bin/openssl rand -hex 24)
  printf '%s\n' "$passphrase" >"$BACKUP_DIR/signing/passphrase"
  echo "    Type this Mac's password in each keychain dialog that opens."
  if ! security export -k "$login_keychain" -t identities -f pkcs12 -P "$passphrase" -o "$BACKUP_DIR/signing/identities.p12"; then
    echo "  ✗ The signing identities were not exported, so nothing was copied after them. Run this again and allow each dialog."
    exit 1
  fi
  printf '%s\n' "$identities" >"$BACKUP_DIR/signing/names"
  # An identity is valid only beside the Apple certificates that issued it, which Xcode adds and a new Mac lacks.
  certificates=$(
    for authority in "Developer ID Certification Authority" "Apple Worldwide Developer Relations Certification Authority"; do
      security find-certificate -a -c "$authority" -p "$login_keychain"
    done
  )
  if [[ -n "$certificates" ]]; then
    /usr/bin/openssl pkcs12 -export -nokeys -passout "pass:$passphrase" -out "$BACKUP_DIR/signing/authorities.p12" <<<"$certificates"
  fi
}

echo "=== Carrying keys and settings ==="

local_version=$("$RSYNC" --version)
require_rsync "this Mac" "$local_version"

if [[ -n "$other_mac" ]]; then
  echo ""
  echo "--- Connecting to $other_mac ---"
  ssh_sockets=$(mktemp -d /tmp/carry.XXXXXX)
  ssh_command=(ssh -o ControlMaster=auto -o "ControlPath=$ssh_sockets/%C" -o ControlPersist=yes)
  trap '"${ssh_command[@]}" -O exit "$other_mac" 2>/dev/null || true; rm -rf "$ssh_sockets"' EXIT
  if ! remote_version=$("${ssh_command[@]}" "$other_mac" "$RSYNC --version"); then
    echo "  ✗ Cannot copy to $other_mac. On that Mac, turn on Remote Login in System Settings >"
    echo "    General > Sharing, and run bootstrap.sh, which installs $RSYNC."
    exit 1
  fi
  require_rsync "$other_mac" "$remote_version"
  "${ssh_command[@]}" "$other_mac" "mkdir -p machine-backup && chmod 700 machine-backup"
  rsync_options+=(-e "${ssh_command[*]}" --rsync-path="$RSYNC")
  destination="$other_mac:machine-backup"
fi

if [[ -d "$BACKUP_DIR" ]]; then
  chmod -RN "$BACKUP_DIR" 2>/dev/null; rm -rf "$BACKUP_DIR"
fi
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

echo ""
echo "--- Copying files ---"

# App signing and Fondly's listing photos, which cannot be made again
carry_signing_identities
carry "$HOME/Keys" Keys
carry "$HOME/.appstoreconnect" appstoreconnect
carry "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles" "Provisioning Profiles"
carry "$HOME/Pictures/Fondly" Fondly

# Secrets. Each Mac has its own SSH key, so either can be revoked alone; only the SSH settings travel.
carry "$HOME/.ssh/config" ssh/config
# A lock file names the Mac that made it, so on another Mac GPG waits on it forever.
carry "$HOME/.gnupg" gnupg --exclude='*.lock' --exclude='.#lk*'
if [[ -d "$HOME/.gnupg" ]]; then
  secret_keys=$(gpg --list-secret-keys --with-colons)
  awk -F: '$1 == "fpr" {print $10}' <<<"$secret_keys" >"$BACKUP_DIR/gnupg-secret-keys"
fi
carry "$HOME/.aws" aws
carry "$HOME/.config/AWSVPNClient" AWSVPNClient
carry "$HOME/.zshrc.local" zshrc.local
carry "$HOME/.config/gh/hosts.yml" gh/hosts.yml
carry "$HOME/.config/graphite/user_config" graphite/user_config
carry "$HOME/.config/acli" acli
carry "$HOME/.config/sourcery/auth.yaml" sourcery/auth.yaml
carry "$HOME/.netrc" netrc
carry "$HOME/.zshenv.local" zshenv.local
# Credentials two projects keep outside their repos: ScreenBuddy's App Store Connect key and the Queenspawn developer identity.
carry "$HOME/.config/screenbuddy" screenbuddy --include='AuthKey_*.p8' --include=config.toml --exclude='*'
carry "$HOME/.config/qg" qg

# Agent settings. Only the files dotfiles does not link: each CLI signs in fresh
# on the other Mac, and its sessions, memories and caches stay with this one.
echo "$HOME" >"$BACKUP_DIR/home"
for settings in .codex/keybindings.json .codex/rules/default.rules .grok/pager.toml; do
  carry "$HOME/$settings" "agent-settings/$settings"
done

# Claude Code keeps these /config choices only in ~/.claude.json, beside the
# account and machine IDs that stay with this Mac.
echo "  ~/.claude.json: respectGitignore, claudeInChromeDefaultEnabled, externalEditorContext"
if [[ -f "$HOME/.claude.json" ]]; then
  mkdir -p "$BACKUP_DIR/agent-settings"
  jq 'with_entries(select(.key | IN("respectGitignore", "claudeInChromeDefaultEnabled", "externalEditorContext")))' \
    "$HOME/.claude.json" >"$BACKUP_DIR/agent-settings/claude-config-choices.json"
else
  echo "    (not found, skipping)"
fi

# Hex's settings, vocabulary and labs, and the OpenCode service its rewrite runs through
carry "$HOME/Library/Application Support/hex/settings.json" hex/settings.json
carry "$HOME/Library/Application Support/hex/personal-commands.json" hex/personal-commands.json
carry "$HOME/.config/opencode/opencode.jsonc" opencode/opencode.jsonc
carry "$HOME/.config/opencode/service.json" opencode/service.json

# History files
for f in .zsh_history .psql_history .python_history .node_repl_history; do
  carry "$HOME/$f" "histories/$f"
done

# Fonts
carry "$HOME/Library/Fonts" Fonts

if [[ -n "$other_mac" ]]; then
  "$RSYNC" "${rsync_options[@]}" "$BACKUP_DIR/" "$destination/"
  rm -rf "$BACKUP_DIR"
  echo ""
  echo "=== Copy complete ==="
  echo "On $other_mac, run restore.sh; it finds the copy in ~/machine-backup"
  exit 0
fi

# Create encrypted zip
echo ""
echo "--- Creating encrypted archive ---"
rm -f "$ARCHIVE"
cd "$(dirname "$BACKUP_DIR")"
zip -r -e "$ARCHIVE" "$(basename "$BACKUP_DIR")"
chmod -RN "$BACKUP_DIR" 2>/dev/null; rm -rf "$BACKUP_DIR"

echo ""
echo "=== Archive complete ==="
echo "Archive: $ARCHIVE"

# Serve the archive over HTTP for the other Mac to download
local_ip=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)
if [[ -n "$local_ip" ]]; then
  echo ""
  echo "Serving archive at http://$local_ip:8000/$(basename "$ARCHIVE")"
  echo "On the other Mac, run:"
  echo "  curl -o ~/Desktop/$(basename "$ARCHIVE") http://$local_ip:8000/$(basename "$ARCHIVE")"
  echo ""
  echo "Press Ctrl-C when transfer is complete."
  cd "$(dirname "$ARCHIVE")" && python3 -m http.server 8000
else
  echo ""
  echo "Could not determine local IP. Transfer manually:"
  open -R "$ARCHIVE"
fi

echo ""
echo "On the other Mac, run bootstrap.sh then restore.sh"
