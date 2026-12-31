#!/bin/bash
# Lightweight symlink sync — safe to run repeatedly.
# Run by the com.tylerlaprade.sync-dotfiles LaunchAgent (at login and daily).
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{

_source="${BASH_SOURCE[0]}"
while [[ -L "$_source" ]]; do
  _source="$(readlink "$_source")"
done
DOTFILES="$(cd "$(dirname "$_source")/../.." && pwd)"
# The executables it links run from a snapshot of dotfiles' last commit (scripts/bin/repo-snapshot.sh), so a
# session's half-finished edit never runs in a hook or a command on PATH.
SNAPSHOT="$HOME/.local/share/dotfiles/current"
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
source "$DOTFILES/scripts/sync/one-run-at-a-time.sh"

ROLE=$("$DOTFILES/scripts/bin/machine-role.sh") || exit 1
# The com.tylerlaprade.settings-watch launch agent runs this with --settings-only when a carried settings file changes:
# the pull, the settings syncs and the carry, which commits and pushes only what they changed.
settings_only=0
[[ ${1:-} == --settings-only ]] && settings_only=1

source "$DOTFILES/scripts/sync/report-once.sh"
github_answers() {
  nc -z -G 5 ssh.github.com 443 2>/dev/null
}
github_step() {
  if github_answers; then
    reported_step "$@"
  else
    echo "This Mac can't reach GitHub, so the $1 waits for the next run."
  fi
}

# Each Mac writes its own settings changes into this repo and dotfiles-private and takes the other's, so the daily
# sync carries both repos between the Macs: each Mac takes a repo's latest before it applies anything from it, and
# commits and pushes the files the syncs wrote, which they list in DOTFILES_SYNC_WRITTEN (carry_repo, at the end). A
# checkout on any branch but its default one is left alone.
PRIVATE="$HOME/Code/dotfiles-private"
export DOTFILES_SYNC_WRITTEN="$HOME/.local/state/dotfiles-sync/written"
mkdir -p "${DOTFILES_SYNC_WRITTEN%/*}"
on_default_branch() {
  local repo=$1 branch default
  branch=$(git -C "$repo" branch --show-current) || return 1
  default=$(git -C "$repo" rev-parse --abbrev-ref origin/HEAD) || return 1
  [[ "origin/$branch" == "$default" ]] && return 0
  echo "$repo is on ${branch:-a detached HEAD}, not ${default#origin/}, so the daily sync does not carry it." >&2
  return 1
}
# A pull that waits on another session's uncommitted edits is not a failure: the run goes on with the checkout as it
# is, and the ledger hears once which files it waits on.
pull_repo() {
  local repo=$1 name waiting host
  name="${repo##*/} pull waits"
  on_default_branch "$repo" || return 1
  waiting=$("$DOTFILES/scripts/sync/pull-repo.sh" "$repo") || return 1
  if [[ -z $waiting ]]; then
    report_cleared "$name"
    return 0
  fi
  echo "${repo##*/} was not pulled: uncommitted edits are in files the pull changes: ${waiting//$'\n'/, }"
  host=$(scutil --get LocalHostName) || return 1
  report_once "$name" "The daily sync on $host did not pull ${repo##*/}: uncommitted edits are in files it changes" \
    "Uncommitted edits in $repo to files the newer commits change:"$'\n'"$waiting"$'\n\n'"The run went on with the checkout as it is. The session that owns these edits commits them with commit-own, merging the newer commits first; the next run then pulls. Nothing stashes or overwrites them."
}
listed_written() {
  [[ -f $DOTFILES_SYNC_WRITTEN ]] || return 0
  sort -u "$DOTFILES_SYNC_WRITTEN"
}
# The run's first pull can be minutes old by now, so the repo is pulled again just before the commit, which then
# sits on the newest commits. When that pull waits on files this run wrote, because the other Mac's sync changed them
# too, the commit goes first and a second pull merges the two, settling each setting by the newer change
# (merge-settings.py); the commit is dated to when this run's syncs read the live settings, which is when it first saw
# each change in it. A pull that waits on another session's edits leaves the checkout behind its upstream, so the
# push waits with it: the commit stays here for the next run, or for the next session that pushes.
# Nobody reads these commits before they go out, so a file that would add a private string to the public repo
# (private-strings.py) stays uncommitted on this Mac, where no push can take it, and the ledger hears where it is.
carry_repo() {
  local repo=$1 host listed path status hits checked changed=() clean=()
  on_default_branch "$repo" || return 1
  host=$(scutil --get LocalHostName) || return 1
  "$DOTFILES/scripts/sync/pull-repo.sh" "$repo" >/dev/null || return 1
  listed=$(listed_written) || return 1
  while IFS= read -r path; do
    [[ $path == "$repo"/* ]] || continue
    status=$(git -C "$repo" status --porcelain -- "$path") || return 1
    [[ -n $status ]] && changed+=("${path#"$repo"/}")
  done <<<"$listed"
  if [[ $repo == "$DOTFILES" && ${#changed[@]} -gt 0 ]]; then
    hits=$("$DOTFILES/scripts/sync/private-strings.py" "$repo" "$PRIVATE" "${changed[@]}")
    checked=$?
    case $checked in
      0) report_cleared "dotfiles private strings" ;;
      1)
        for path in "${changed[@]}"; do
          [[ $'\n'$hits == *$'\n'"$path:"* ]] || clean+=("$path")
        done
        changed=("${clean[@]}")
        report_once "dotfiles private strings" "The daily sync on $host held back settings files that would put private strings in the public dotfiles repo" \
          "$hits"$'\n\n'"Each line is a file, the line the commit would add, and the private string in it, from dotfiles-private's private-strings.txt or a Hex vocabulary term the repo does not use. These files stay uncommitted on $host, and each run checks them again; the setting that wrote the string needs to stop carrying it, or it can be left uncommitted."
        ;;
      *) return 1 ;;
    esac
  fi
  if [[ ${#changed[@]} -gt 0 ]]; then
    (cd "$repo" && GIT_AUTHOR_DATE="@$settings_read_at" "$DOTFILES/scripts/bin/commit-own" -m "Synced from $host" -- "${changed[@]}") || return 1
  fi
  if ! git -C "$repo" merge-base --is-ancestor '@{upstream}' HEAD; then
    pull_repo "$repo" || return 1
    git -C "$repo" merge-base --is-ancestor '@{upstream}' HEAD || return 0
  fi
  "$DOTFILES/scripts/sync/push-repo.sh" "$repo"
}
# A listed file stays listed while it differs from its repo's last commit, so a commit that failed is tried again.
keep_uncommitted_written() {
  local listed path repo status kept=''
  listed=$(listed_written) || return 1
  while IFS= read -r path; do
    for repo in "$DOTFILES" "$PRIVATE"; do
      [[ $path == "$repo"/* ]] || continue
      status=$(git -C "$repo" status --porcelain -- "$path") || continue
      [[ -n $status ]] && kept+="$path"$'\n'
    done
  done <<<"$listed"
  printf '%s' "$kept" >"$DOTFILES_SYNC_WRITTEN"
}
if [[ ${1:-} == --monthly-private ]]; then
  settings_read_at=$(date +%s)
  DOTFILES_SYNC_WRITTEN="$HOME/.local/state/dotfiles-sync/written-monthly"
  on_default_branch "$PRIVATE" || exit 1
  waiting=$("$DOTFILES/scripts/sync/pull-repo.sh" "$PRIVATE") || exit 1
  [[ -z $waiting ]] || { echo "Private settings pull waits for local edits" >&2; exit 1; }
  edits=$("$DOTFILES/scripts/sync/settings-code-edits.sh" "$DOTFILES") || exit 1
  [[ -z $edits ]] || { echo "Private settings wait for committed sync code" >&2; exit 1; }
  result=0
  "$DOTFILES/scripts/sync/sync-macos-defaults.py" --monthly || result=$?
  carry_repo "$PRIVATE" >&2 || exit 1
  keep_uncommitted_written || exit 1
  git -C "$PRIVATE" merge-base --is-ancestor HEAD '@{upstream}' || exit 1
  exit "$result"
fi
if [[ -z "${RUN_BY_INSTALL:-}" && -z "${DOTFILES_PULLED:-}" ]]; then
  for ((seconds_waited = 0; seconds_waited < 60; seconds_waited += 5)); do
    github_answers && break
    sleep 5
  done
  github_step "dotfiles pull" pull_repo "$DOTFILES"
  DOTFILES_PULLED=1 exec "$DOTFILES/scripts/sync/sync-dotfiles.sh" "$@"
fi

# The snapshots come right after dotfiles' own pull, since the hooks, scripts and launch agents it just pulled run from
# them (scripts/bin/repo-snapshot.sh): dotfiles' own, which the pull's git hook already refreshed and this makes sure
# exists, as a new Mac needs, and the agents repo's. The agents pull reports any uncommitted edit it waits on, as the
# other pulls do.
reported_step "dotfiles snapshot" "$DOTFILES/scripts/bin/repo-snapshot.sh" dotfiles
if [[ $settings_only -eq 0 && -d "$HOME/Code/agents/.git" ]]; then
  github_step "agents pull" pull_repo "$HOME/Code/agents"
  reported_step "agents snapshot" "$DOTFILES/scripts/bin/repo-snapshot.sh" agents
fi

# Only committed code may write the settings both Macs take: the personal Mac pushes what its syncs write and the
# agent Mac applies it, so a bug in an edit a session has in progress would reach both. While the settings syncs' own
# code has uncommitted edits, those syncs and the push wait for the commit, and the ledger hears once which files.
settings_wait=$("$DOTFILES/scripts/sync/settings-code-edits.sh" "$DOTFILES") || settings_wait="(git could not list the edits)"
settings_ready() {
  [[ -z $settings_wait ]]
}
if settings_ready; then
  report_cleared "settings wait"
else
  echo "The settings syncs wait: their code has uncommitted edits: ${settings_wait//$'\n'/, }"
  host=$(scutil --get LocalHostName)
  report_once "settings wait" "The daily sync on $host skipped its settings syncs: their code has uncommitted edits" \
    "Uncommitted edits in $DOTFILES:"$'\n'"$settings_wait"$'\n\n'"Until they are committed, the settings syncs and the push of what they write wait, so only committed code writes the settings both Macs take. The session that owns these edits commits them with commit-own; the next run then syncs."
fi

# The syncs that carry settings both ways between this Mac and the repo. They wait while their code has uncommitted
# edits. install.sh runs the macOS settings sync itself.
sync_settings() {
  if [[ -d "$PRIVATE" ]]; then
    github_step "dotfiles-private pull" pull_repo "$PRIVATE"
  else
    echo "⚠️  Clone tylerlaprade/dotfiles-private into ~/Code/dotfiles-private so Hex's vocabulary syncs."
  fi
  settings_ready || return 0
  # Normalize settings.json to match Claude Code's native JSON serializer so TUI setting toggles don't create
  # formatting-only diffs.
  "$DOTFILES/scripts/sync/format-claude-settings.py" "$DOTFILES/.claude/settings.json"
  reported_step "app settings" "$DOTFILES/scripts/sync/sync-app-settings.py"
  reported_step "global hooks" "$DOTFILES/scripts/sync/global_hooks.py"
  # Helix languages.toml keeps the Sourcery token out of the repo, so the live file is a copy, which replaces an old
  # link the sync would otherwise write through.
  local helix="$HOME/.config/helix/languages.toml"
  [[ -L $helix ]] && rm "$helix"
  "$DOTFILES/scripts/sync/sync-helix-languages.py" "$DOTFILES/.config/helix/languages.toml" "$helix"
  # Graphite's preferences, with its authToken kept local. A missing base adopts the repo file inside the script.
  local graphite="$DOTFILES/.config/graphite/preferences.json"
  if [[ -f $graphite ]] && command -v gt >/dev/null 2>&1; then
    "$DOTFILES/scripts/sync/sync-graphite.py" "$graphite" "$HOME/.config/graphite/user_config"
  fi
  # Hex's settings, through its own command, and its vocabulary, which lives in dotfiles-private because it names
  # people.
  reported_step "Hex settings" "$DOTFILES/scripts/sync/sync-hex.py"
  if [[ -z "${RUN_BY_INSTALL:-}" ]]; then
    reported_step "Codex settings" "$DOTFILES/scripts/sync/sync-codex-settings.py"
    local macos_args=()
    local watch_args=(--holding-turn)
    if [[ $settings_only -eq 1 ]]; then
      macos_args+=(--watch-run)
      watch_args=()
    fi
    reported_step "macOS settings" "$DOTFILES/scripts/sync/sync-macos-defaults.py" "${macos_args[@]}"
    reported_step "settings watch" "$DOTFILES/scripts/sync/sync-settings-watch.py" "${watch_args[@]}"
    # Browser-wide Chromium settings (Memory Saver etc.) live in Local State, which neither Brave Sync nor the defaults
    # snapshot covers.
    reported_step "browser settings" "$DOTFILES/scripts/sync/browser-settings.sh"
  fi
}
# install.sh's own settings sync runs after this, so the files it writes go with the next daily sync.
carry_repos() {
  settings_ready || return 0
  [[ -n "${RUN_BY_INSTALL:-}" ]] || github_step "dotfiles push" carry_repo "$DOTFILES"
  if [[ -d "$PRIVATE" ]]; then
    github_step "dotfiles-private push" carry_repo "$PRIVATE"
  fi
}
back_up_to_agent_mac() {
  local agent_mac
  agent_mac=$(awk '$2 == "agent" { print $1; exit }' "$DOTFILES/scripts/setup/machines.conf").local
  reported_step "agent history backup" "$SNAPSHOT/scripts/bin/heavy" "$SNAPSHOT/scripts/sync/history_backup.py" "$1" "$agent_mac"
}
missed_backup_is_due() {
  local missed="$HOME/.local/state/history-restic/missed" hours_old
  [[ -f $missed ]] || return 1
  hours_old=$(/usr/bin/find "$missed" -mmin +180) || return 1
  [[ -n $hours_old ]]
}
on_low_battery() {
  local battery
  battery=$(pmset -g batt) || return 1
  [[ $battery == *"'Battery Power'"* && $battery =~ ([0-9]+)% ]] && ((BASH_REMATCH[1] < 20))
}
if [[ $settings_only -eq 1 ]]; then
  if on_low_battery; then
    echo "On battery below 20%, so the daily sync carries these settings instead."
    exit 0
  fi
  settings_read_at=$(date +%s)
  sync_settings
  carry_repos
  keep_uncommitted_written
  reported_step "daily sync's launch agent" "$DOTFILES/scripts/sync/restart-changed-agents.py" \
    --only com.tylerlaprade.sync-dotfiles
  if missed_backup_is_due; then
    back_up_to_agent_mac retry
  fi
  exit
fi

finish_worker_trial() {
  local profile end now target
  end=$(<"$SNAPSHOT/scripts/setup/codex-worker-until") || return 1
  [[ $end =~ ^[1-9][0-9]*$ ]] || return 1
  now=$(date +%s) || return 1
  (( now >= end )) || return 0
  for profile in "$HOME"/.codex/worker-*.config.toml; do
    [[ -L $profile ]] || continue
    target=$(readlink "$profile") || return 1
    [[ $target == "$SNAPSHOT/scripts/setup/codex-worker.config.toml" ]] || continue
    "$SNAPSHOT/scripts/bin/agent-sweep" --auto-mode >/dev/null || return 1
    "$SNAPSHOT/scripts/bin/probe-purge" --expire-codex-worker-profiles
    return $?
  done
  return 0
}

select_brave() {
  local browse="$HOME/.local/bin/browse" brave state
  [[ -x "$browse" ]] || return 0
  state=$("$browse" status --json) || return 1
  brave=$(jq -r '
    .extension | [.browsers[]? | select(.name | startswith("Brave on "))] as $brave
    | if any($brave[]; .preferred) then empty
      elif ($brave | length) == 1 then $brave[0].id
      elif ($brave | length) > 1 then error("Choose a Brave profile with browse set browser")
      else empty end' <<<"$state") || return 1
  [[ -z "$brave" ]] || "$browse" set browser "$brave"
}

# Upgrades come before the links below, which put back the cargo-clippy link that rustup's update replaces with its
# own proxy.
if [[ -z "${RUN_BY_INSTALL:-}" ]]; then
  reported_step "Browse browser" select_brave
  reported_step "Codex worker profiles" finish_worker_trial
  reported_step "tool upgrades" "$DOTFILES/scripts/sync/upgrade-tools.sh"
  github_step "recovery update check" "$SNAPSHOT/scripts/sync/check-recovery-updates.py"
  if [[ $ROLE == agent ]]; then
    github_step "daily Mac checks" "$SNAPSHOT/scripts/ci/daily-mac-result.py" tylerlaprade/dotfiles daily-mac.yml
    github_step "session-guard's daily Mac checks" "$SNAPSHOT/scripts/ci/daily-mac-result.py" tylerlaprade/session-guard mac.yml
    github_step "claude-title's daily Mac checks" "$SNAPSHOT/scripts/ci/daily-mac-result.py" tylerlaprade/claude-title mac.yml
  fi
  reported_step "Xcode components" "$DOTFILES/scripts/sync/check-xcode-components.sh"
fi
settings_read_at=$(date +%s)

# Live files that sync_settings keeps as copies merged with the repo's: link_tree skips them, so it never links over
# a copy, which once backed one up as `.pre-dotfiles-*` on every run.
DEDICATED_SYNC_PATHS=()

# Only what the repo tracks is linked: tools leave caches in the checkout, such as .ruff_cache, that hold no settings.
# A path outside the checkout, such as the snapshot of the last commit, is linked as named.
if ! tracked_paths=$(git -C "$DOTFILES" ls-files); then
  echo "git could not list what dotfiles tracks, so nothing is linked." >&2
  exit 1
fi
tracked() {
  local relative=${1#"$DOTFILES"/}
  [[ $relative == "$1" || $'\n'"$tracked_paths"$'\n' == *$'\n'"$relative"$'\n'* || $'\n'"$tracked_paths" == *$'\n'"$relative/"* ]]
}

link() {
  local src="$1" dst="$2"
  tracked "$src" || return 0
  if [[ -L "$dst" ]]; then
    local linked
    linked=$(readlink "$dst")
    [[ $linked == "$src" ]] || ln -snf "$src" "$dst"
  elif [[ -e "$dst" ]]; then
    local backup
    backup="${dst}.pre-dotfiles-$(date +%Y%m%d%H%M%S)"
    mv "$dst" "$backup"
    echo "ℹ️  Backed up $dst -> $backup"
    ln -s "$src" "$dst"
  else
    ln -s "$src" "$dst"
  fi
}

# Recursively link leaf files/symlinks from src_dir into dst_dir,
# creating subdirectories as needed. This avoids replacing directories
# so programs can create their own local files alongside tracked ones.
link_tree() {
  local src_dir="${1%/}" dst_dir="$2"
  tracked "$src_dir" || return 0
  # Replace directory-level symlinks with real directories
  if [[ -L "$dst_dir" ]]; then
    rm "$dst_dir"
  fi
  mkdir -p "$dst_dir"
  for item in "$src_dir"/*; do
    [[ -e "$item" || -L "$item" ]] || continue
    local name
    name="$(basename "$item")"
    local dst="$dst_dir/$name"
    local skip=0
    for skip_path in "${DEDICATED_SYNC_PATHS[@]}"; do
      [[ "$dst" == "$skip_path" ]] && skip=1 && break
    done
    [[ $skip -eq 1 ]] && continue
    if [[ -d "$item" && ! -L "$item" ]]; then
      link_tree "$item" "$dst"
    else
      link "$item" "$dst"
    fi
  done
}

# Helix's languages.toml, and the settings files apps write for themselves, are each a copy that sync_settings merges
# with the repo's; the com.tylerlaprade.app-settings launch agent also updates the apps' copies when a session edits
# the repo's.
DEDICATED_SYNC_PATHS+=(
  "$HOME/.config/helix/languages.toml"
  "$HOME/.config/zed/settings.json"
  "$HOME/.config/muse/settings.json"
  "$HOME/.gemini/antigravity-cli/settings.json"
  "$HOME/.grok/config.toml"
  "$HOME/.config/opencode/plugins/heavy-guard"
)

# ~/.config/*
for dir in "$DOTFILES"/.config/*/; do
  link_tree "$dir" "$HOME/.config/$(basename "$dir")"
done

# Biome and Pyrefly resolve Queenspawn's policy paths two levels above the checkout.
worktree_config="$HOME/Code/.worktrees/.config"
mkdir -p "$worktree_config/biome" "$worktree_config/pyrefly"
link "$HOME/.config/biome/biome.jsonc" "$worktree_config/biome/biome.jsonc"
link "$HOME/.config/pyrefly/pyrefly.toml" "$worktree_config/pyrefly/pyrefly.toml"

go2rust_lead="$HOME/Code/go2rust/hermit"
if [[ -d "$go2rust_lead" ]]; then
  mkdir -p "$go2rust_lead/.claude"
  link "$HOME/.local/share/agents/current/hermit/settings.json" "$go2rust_lead/.claude/settings.local.json"
fi
reported_step "Spotlight Search Privacy" /bin/bash "$SNAPSHOT/scripts/setup/apply-spotlight-privacy.sh"

# ~/.claude/* (skip machine-local files)
mkdir -p "$HOME/.claude"
for item in "$DOTFILES"/.claude/*; do
  local_name="$(basename "$item")"
  [[ "$local_name" == "settings.local.json" || "$local_name" == "settings.json" ]] && continue
  [[ "$local_name" == "hooks" || "$local_name" == "statusline.sh" ]] && item="$SNAPSHOT/.claude/$local_name"
  if [[ "$local_name" == "plugins" ]]; then
    continue  # managed by extraKnownMarketplaces in settings.json
  elif [[ -d "$item" && ! -L "$item" ]]; then
    link_tree "$item" "$HOME/.claude/$local_name"
  else
    link "$item" "$HOME/.claude/$local_name"
  fi
done
# The Claude, Codex and Grok hooks keep supervision state here, which a restart keeps.
mkdir -p "$HOME/.local/state/agents"

# Shared global agent prefs (all hosts). Claude Code has no user-level
# AGENTS.md, so ~/.claude/CLAUDE.md links straight to the shared file. Keep
# it out of this repo's .claude/: a .claude/CLAUDE.md in the working tree
# counts as project instructions and would suppress this repo's AGENTS.md.
mkdir -p "$HOME/.agents"
link "$DOTFILES/.agents/AGENTS.md" "$HOME/.agents/AGENTS.md"
link "$DOTFILES/.agents/AGENTS.md" "$HOME/.claude/CLAUDE.md"

# Codex global instructions.
mkdir -p "$HOME/.codex"
link "$DOTFILES/.agents/AGENTS.md" "$HOME/.codex/AGENTS.md"

# Codex skills — symlink each from .codex/skills/ (skip .system, owned by Codex).
mkdir -p "$HOME/.codex/skills"
for item in "$DOTFILES"/.codex/skills/*; do
  [[ -e "$item" || -L "$item" ]] || continue
  link "$item" "$HOME/.codex/skills/$(basename "$item")"
done
link "$DOTFILES/.codex/hooks/global.json" "$HOME/.codex/hooks.json"
# install.sh links before it installs Codex, so it trusts the hooks itself once Codex is there.
if [[ -z "${RUN_BY_INSTALL:-}" ]] && command -v codex >/dev/null 2>&1; then
  reported_step "Codex hook trust" "$DOTFILES/scripts/sync/trust-codex-hooks.py"
fi

mkdir -p "$HOME/.gemini/config"
link "$DOTFILES/.gemini/config/hooks.json" "$HOME/.gemini/config/hooks.json"
mkdir -p "$HOME/.config/opencode/plugins"
link "$DOTFILES/.config/opencode/plugins/heavy-guard" "$HOME/.config/opencode/plugins/heavy-guard"

# Grok global rules. Pair with [compat.claude] agents = false in
# ~/.grok/config.toml so Grok does not load the same file twice through
# ~/.claude/CLAUDE.md.
mkdir -p "$HOME/.grok/rules"
link "$DOTFILES/.agents/AGENTS.md" "$HOME/.grok/rules/agents.md"
mkdir -p "$HOME/.grok/hooks"
link "$DOTFILES/.grok/hooks/git-signing-guard.json" "$HOME/.grok/hooks/git-signing-guard.json"
link "$DOTFILES/.grok/hooks/heavy-guard.json" "$HOME/.grok/hooks/heavy-guard.json"
link "$DOTFILES/.grok/hooks/manifest-guard.json" "$HOME/.grok/hooks/manifest-guard.json"
link "$DOTFILES/.grok/hooks/dialog-walkaway.json" "$HOME/.grok/hooks/dialog-walkaway.json"
link "$DOTFILES/.grok/hooks/session-observer.json" "$HOME/.grok/hooks/session-observer.json"
link "$DOTFILES/.grok/hooks/outward-acts.json" "$HOME/.grok/hooks/outward-acts.json"

# Agent Skills (agentskills.io standard) — symlink each skill folder as a whole
# so the dir stays a single link instead of a per-file mirror.
mkdir -p "$HOME/.agents/skills"
for item in "$DOTFILES"/.agents/skills/*; do
  [[ -e "$item" || -L "$item" ]] || continue
  link "$item" "$HOME/.agents/skills/$(basename "$item")"
done

# Tyler's voice lives in the private tylerbench repo; every agent gets its skill.
TYLERBENCH_SKILL="$HOME/Code/tylerbench/skills/tylerbench"
if [[ -d "$TYLERBENCH_SKILL" ]]; then
  link "$TYLERBENCH_SKILL" "$HOME/.claude/skills/tylerbench"
  link "$TYLERBENCH_SKILL" "$HOME/.codex/skills/tylerbench"
  link "$TYLERBENCH_SKILL" "$HOME/.agents/skills/tylerbench"
else
  echo "⚠️  Clone tylerlaprade/tylerbench into ~/Code/tylerbench so agents can write in Tyler's voice."
fi

for item in "$HOME"/Code/agents/skills/*/; do
  [[ -d "$item" ]] || continue
  for harness in .claude .codex .agents; do
    link "${item%/}" "$HOME/$harness/skills/$(basename "$item")"
  done
done

# ~/.gitconfig stays a real file so machine-local keys (CodeRabbit's machine
# id) are not written into the shared repo. Git reads the shared settings
# through an include.
ensure_gitconfig() {
  local shared="$DOTFILES/.gitconfig"
  local dest="$HOME/.gitconfig"
  local machine_id=""
  if [[ -e "$dest" || -L "$dest" ]]; then
    machine_id=$(git config --file "$dest" --get coderabbit.machineId 2>/dev/null || true)
  fi
  if [[ -L "$dest" ]]; then
    rm "$dest"
  fi
  if [[ ! -f "$dest" ]]; then
    printf '[include]\n\tpath = %s\n' "$shared" > "$dest"
  else
    local include_paths
    include_paths=$(git config --file "$dest" --get-all include.path 2>/dev/null || true)
    if ! grep -Fxq "$shared" <<< "$include_paths"; then
      git config --file "$dest" --add include.path "$shared"
    fi
  fi
  # GitHub URLs go over SSH only on a Mac whose SSH key GitHub accepts. Elsewhere, as on a new Mac before its GitHub
  # step, they stay on HTTPS, which public code needs no key for; Homebrew's git reads this file whatever its caller set.
  local over_ssh="$DOTFILES/scripts/setup/github-over-ssh.gitconfig"
  local includes github_answer
  includes=$(git config --file "$dest" --get-all include.path || true)
  if ! grep -Fxq "$over_ssh" <<<"$includes"; then
    github_answer=$(ssh -T -o BatchMode=yes -o ConnectTimeout=10 git@github.com 2>&1 || true)
    if [[ $github_answer == *"successfully authenticated"* ]]; then
      git config --file "$dest" --add include.path "$over_ssh"
    fi
  fi
  if [[ -n "$machine_id" ]]; then
    local current=""
    current=$(git config --file "$dest" --get coderabbit.machineId 2>/dev/null || true)
    if [[ "$current" != "$machine_id" ]]; then
      git config --file "$dest" coderabbit.machineId "$machine_id"
    fi
  fi
}

# ~/.*rc, ~/.gitconfig, etc.
for item in "$DOTFILES"/.[!.]*; do
  local_name="$(basename "$item")"
  [[ "$local_name" == ".git" || "$local_name" == ".config" || "$local_name" == ".claude" || "$local_name" == ".codex" || "$local_name" == ".agents" || "$local_name" == ".vscode" ]] && continue
  if [[ "$local_name" == ".gitconfig" ]]; then
    ensure_gitconfig
    continue
  fi
  if [[ -d "$item" && ! -L "$item" ]]; then
    link_tree "$item" "$HOME/$local_name"
  else
    link "$item" "$HOME/$local_name"
  fi
done

# ~/Library/KeyBindings
link_tree "$DOTFILES/.config/KeyBindings" "$HOME/Library/KeyBindings"

# Warn about macOS Application Support configs shadowing ~/.config/
for app_dir in "$HOME/Library/Application Support"/*/; do
  [[ -d "$app_dir" ]] || continue
  app_basename="$(basename "$app_dir")"
  app_tail="${app_basename##*.}"
  for cfg_dir in "$DOTFILES"/.config/*/; do
    cfg_name="$(basename "$cfg_dir")"
    app_tail_lower="$(echo "$app_tail" | tr '[:upper:]' '[:lower:]')"
    app_base_lower="$(echo "$app_basename" | tr '[:upper:]' '[:lower:]')"
    cfg_lower="$(echo "$cfg_name" | tr '[:upper:]' '[:lower:]')"
    if [[ "$app_tail_lower" == "$cfg_lower" || "$app_base_lower" == "$cfg_lower" ]]; then
      for cfg_file in "$cfg_dir"/*; do
        [[ -f "$cfg_file" ]] || continue
        shadow="$app_dir/$(basename "$cfg_file")"
        [[ -f "$shadow" && ! -L "$shadow" ]] && echo "⚠️  $shadow shadows ~/.config/$cfg_name/ — delete it to use the dotfiles version"
      done
      break
    fi
  done
done

if [[ $ROLE == agent && ! -e "$HOME/.config/session-guard/log-only" ]]; then
  mkdir -p "$HOME/.config/session-guard"
  touch "$HOME/.config/session-guard/log-only"
fi

# LaunchAgents: the shared jobs, then the ones only this Mac's role runs
mkdir -p "$HOME/Library/LaunchAgents"
for plist in "$DOTFILES"/LaunchAgents/*.plist "$DOTFILES/LaunchAgents/$ROLE"/*.plist; do
  [[ -f "$plist" ]] || continue
  # sync-settings-watch.py writes this agent's own copy, with the WatchPaths the repo's plist leaves out.
  [[ ${plist##*/} != com.tylerlaprade.settings-watch.plist ]] || continue
  link "$plist" "$HOME/Library/LaunchAgents/$(basename "$plist")"
done
if [[ -z "${RUN_BY_INSTALL:-}" ]]; then
  waiting_agents=$(reported_step "launch agent restarts" "$DOTFILES/scripts/sync/restart-changed-agents.py" \
    --leave com.tylerlaprade.sync-dotfiles)
  if [[ -n $waiting_agents ]]; then
    echo "$waiting_agents"
    host=$(scutil --get LocalHostName)
    report_once "launch agents waiting on Tyler" "The daily sync on $host left launch agents on old code until Tyler agrees to restart them" \
      "$waiting_agents"$'\n\n'"Tyler would notice each of these restarting, so the sync leaves them running. Tell him what each restart does, and run its command once he agrees."
  else
    report_cleared "launch agents waiting on Tyler"
  fi
fi

# scripts/bin -> ~/.local/bin
mkdir -p "$HOME/.local/bin"
for script in "$SNAPSHOT"/scripts/bin/*.sh; do
  link "$script" "$HOME/.local/bin/$(basename "$script" .sh)"
done

# This script itself -> ~/.local/bin
link "$DOTFILES/scripts/sync/sync-dotfiles.sh" "$HOME/.local/bin/sync-dotfiles"

# Make the personal lint policy transparent to cargo, editors, hooks, and agents.
# The wrapper resolves the real toolchain binary through rustup, so this link
# replaces only rustup's cargo-clippy proxy, not Clippy itself.
link "$SNAPSHOT/scripts/cargo-clippy.py" "$HOME/.cargo/bin/cargo-clippy"

# The rust-analyzer-shared Claude plugin starts this by name.
link "$SNAPSHOT/scripts/ra-agent-shim.py" "$HOME/.local/bin/ra-agent-shim"

# Hex's command, as its Homebrew cask would link it; install-hex.sh installs Hex from its dev channel instead.
hex_command=/Applications/Hex.app/Contents/MacOS/hex
[[ -x "$hex_command" ]] && link "$hex_command" "$HOME/.local/bin/hex"

# Links whose repo file was removed or renamed, or that the repo never tracked, and the folders they leave empty.
# macOS asks before any app reads Desktop, Documents or Downloads, and no link lives in the folders macOS keeps for a
# person's own files, so the search skips them.
links_into_repo=$(find "$HOME" "$HOME/Library/LaunchAgents" "$HOME/Library/KeyBindings" -maxdepth 5 \
  \( -path "$HOME/Library" -o -path "$HOME/Code" -o -path "$HOME/.Trash" -o -path "$HOME/.cache" -o -path "$HOME/.rustup" -o -path "$HOME/.cargo/registry" \
  -o -path "$HOME/Desktop" -o -path "$HOME/Documents" -o -path "$HOME/Downloads" -o -path "$HOME/Movies" -o -path "$HOME/Music" -o -path "$HOME/Pictures" -o -path "$HOME/Public" \) -prune \
  -o -type l \( -lname "$DOTFILES/*" -o -lname "$SNAPSHOT/*" \) -print) || true
while IFS= read -r stale; do
  [[ -n $stale ]] || continue
  target=$(readlink "$stale") || target=""
  [[ -e $stale ]] && tracked "$target" && continue
  rm -v "$stale"
  rmdir -p "${stale%/*}" 2>/dev/null || true
done <<<"$links_into_repo"

if ! command -v recall >/dev/null 2>&1; then
  github_step "recall" uv tool install git+https://github.com/tylerlaprade/recall
fi
if command -v recall-skill >/dev/null 2>&1; then
  reported_step "recall skill" recall-skill install
fi

sync_settings
if [[ -z "${RUN_BY_INSTALL:-}" ]]; then
  reported_step "instruction coverage" "$DOTFILES/scripts/sync/instruction_coverage.py"
fi

# Apps and ~/.config folders whose settings nothing above carries, reported to the agent ledger once each.
"$DOTFILES/scripts/sync/check-app-settings.py"

if [[ -z "${RUN_BY_INSTALL:-}" ]]; then
  history_backup="$SNAPSHOT/scripts/sync/history_backup.py"
  case "$ROLE" in
    agent)
      reported_step "agent history backup" "$SNAPSHOT/scripts/bin/heavy" "$history_backup" agent
      reported_step "agent history iCloud" "$history_backup" publish
      ;;
    personal)
      back_up_to_agent_mac personal
      ;;
    *)
      echo "Unknown backup role $ROLE" >&2
      exit 1
      ;;
  esac
fi

carry_repos
keep_uncommitted_written
exit
}
