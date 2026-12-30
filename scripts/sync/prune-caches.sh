#!/bin/bash
# Reclaim regenerable caches. Does not cargo-clean — cargo-sweep owns unused
# target dirs with a 14-day window. Triggered weekly by
# ~/Library/LaunchAgents/com.tylerlaprade.prune-caches.plist.
set -euo pipefail

export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

run_started=$(date)
echo "=== $run_started ==="

check_open_files() {
  local report status line
  file_status=unknown
  status=0
  report=$(lsof +w -V "$@" 2>&1) || status=$?
  [[ "$status" == 1 && -n "$report" ]] || return 0
  while IFS= read -r line; do
    [[ "$line" == 'lsof: no file use located: '/* ]] || return 0
  done <<< "$report"
  file_status=unused
}

if command -v brew >/dev/null; then
  brew cleanup -q --prune=14 || true
fi

if command -v uv >/dev/null; then
  uv cache prune || true
fi

# Gone devices/runtimes only. Installed runtimes (FondlyTest / iOS 26) stay.
(
  xcrun --find simctl >/dev/null 2>&1 || export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
  if xcrun xcodebuild -checkFirstLaunchStatus >/dev/null 2>&1; then
    xcrun simctl delete unavailable || true
  else
    echo "Skipping simulator cleanup: full Xcode is missing or its first-launch setup is incomplete" >&2
  fi
)

# Xcode rewrites each project's info.plist whenever it opens the project.
derived="$HOME/Library/Developer/Xcode/DerivedData"
if [[ -d "$derived" ]]; then
  stale_after=$(( $(date +%s) - 14 * 86400 ))
  for project in "$derived"/*/; do
    [[ -d "$project" ]] || continue
    opened=$(stat -f %m "$project/info.plist" 2>/dev/null) || continue
    if (( opened < stale_after )); then
      rm -rf "$project"
      echo "Removed DerivedData $(basename "$project")"
    fi
  done
fi

# Chrome and Brave copy themselves here when they update while running, and a
# copy outlives the browser that used it. The running browser keeps files
# open in its own copy, so a copy nothing has open is a leftover.
clones="$(getconf DARWIN_USER_TEMP_DIR)../X"
for clone in "$clones"/*.code_sign_clone/code_sign_clone.*; do
  [[ -d "$clone" ]] || continue
  check_open_files +D "$clone"
  if [[ "$file_status" == unused ]]; then
    rm -rf "$clone"
    echo "Removed browser update copy $clone"
  fi
done

if command -v rustup >/dev/null; then
  rustup set profile minimal >/dev/null
  rustup component remove rust-docs >/dev/null 2>&1 || true
fi

# Native Claude Code installer keeps every version. Keep the two newest.
versions="$HOME/.local/share/claude/versions"
if [[ -d "$versions" ]]; then
  old=$(
    for version in "$versions"/*; do
      [[ -f "$version" && ! -L "$version" ]] || continue
      name=${version##*/}
      [[ "$name" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
      printf '%s\n' "$name"
    done | sort -t. -k1,1n -k2,2n -k3,3n | awk -v keep=2 ' { n[++c]=$0 } END { for (i=1;i<=c-keep;i++) print n[i] }'
  )
  if [[ -n "$old" ]]; then
    while IFS= read -r name; do
      version="$versions/$name"
      [[ "$HOME/.local/bin/claude" -ef "$version" ]] && continue
      check_open_files -- "$version"
      if [[ "$file_status" == unused ]]; then
        rm -f "$version"
        echo "Removed claude version $name"
      fi
    done <<< "$old"
  fi
fi

# Homebrew's node is the only Node; leftover nvm and fnm trees do not come back unless reinstalled.
for node_manager_dir in "$HOME/.nvm" "$HOME/.local/share/fnm" "$HOME/.local/state/fnm_multishells"; do
  if [[ -d "$node_manager_dir" ]]; then
    rm -rf "$node_manager_dir"
    echo "Removed leftover $node_manager_dir"
  fi
done
