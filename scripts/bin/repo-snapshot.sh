#!/bin/zsh
# repo-snapshot NAME — extracts the last commit of ~/Code/NAME into ~/.local/share/NAME/<commit> and points
# ~/.local/share/NAME/current at it, so what runs from there runs committed code only, and an edit goes live when it is
# committed. It serves agents, whose hooks, watchers and launch agents run from its snapshot (~/Code/agents/
# lib/snapshot.py says how), and dotfiles, whose executables do: the scripts/bin on PATH and the hooks, status line and
# launch agent programs the sync links. Git runs it after each commit, merge, rewrite and checkout in either repo
# (.config/git/NAME.gitconfig), and the daily sync runs it too, which gives a new Mac its first snapshots. It runs from
# the working tree itself, since something has to build the first snapshot.
#
# It precompiles the snapshot's Python, so the first run after a commit pays no compile time, and checks the syntax of
# each bash, sh or zsh script, by its shebang, that changed since the live commit, so the check stays fast. A commit
# with a syntax error in either never goes live, since a broken hook such as heavy-guard would block every session:
# the snapshot stays on the last commit that built, the commit's output says why, and
# ~/.local/state/repo-snapshot/NAME.failed holds that commit and the errors, for the stuck scan to report on each Mac
# until a later commit builds.
# It keeps the commit current before this one as previous, for a hook that started just before the switch, and removes
# any older snapshot once no process holds a lock on its .in-use file, as each long-running process from a snapshot
# does. When a new snapshot changes .codex/hooks/global.json, it runs scripts/sync/trust-codex-hooks.py, since Codex
# stops each new session at a review prompt until a changed hook is trusted. A trust that fails never fails the commit.
# To run the working tree again at once, as when a committed hook breaks every session, point current at it:
# `ln -sfh ~/Code/NAME ~/.local/share/NAME/current`; the next commit's snapshot takes over again.
set -euo pipefail
zmodload zsh/system
zmodload zsh/stat
name=$1
repository=$HOME/Code/$name
snapshots=$HOME/.local/share/$name
failure=$HOME/.local/state/repo-snapshot/$name.failed
mkdir -p $snapshots
: >> $snapshots/.lock
zsystem flock $snapshots/.lock
rm -rf $snapshots/.staging-*(N/)
commit=$(git -C $repository rev-parse --verify HEAD) || [[ -n $commit ]]
live=()
changed=()
zstat -L -A live +link $snapshots/current 2>/dev/null || live=()
if [[ ! -d $snapshots/$commit ]]; then
  staging=$(mktemp -d $snapshots/.staging-XXXXXX) || [[ -d $staging ]]
  git -C $repository archive --format=tar $commit | tar -x -C $staging
  : > $staging/.in-use
  since_live='|failed'
  (( ! $#live )) || since_live=$(git -C $repository diff --name-only --no-renames --diff-filter=d ${live[1]} $commit -- 2>/dev/null || print -rn -- '|failed') || true
  if [[ $since_live != *'|failed' ]]; then
    changed=(${(f)since_live})
  else
    changed=(${(f)"$(git -C $repository ls-tree -r --name-only $commit)"}) || (( $#changed ))
  fi
  problems=""
  for file in $changed; do
    [[ -f $staging/$file && ! -L $staging/$file ]] || continue
    shebang=""
    read -r shebang < $staging/$file || true
    [[ $shebang == '#!'* ]] || continue
    words=(${=shebang#??})
    shell=${words[1]:-}
    [[ ${shell:t} == env ]] && shell=${${words[2,-1]:#-*}[1]:-}
    if [[ ${shell:t} == (bash|sh|zsh) ]]; then
      said=$($shell -n $staging/$file 2>&1 || print -rn -- '|failed') || true
      [[ $said != *'|failed' ]] || problems+=${said%'|failed'}
    fi
  done
  compiled=$(/opt/homebrew/bin/python3 -I -m compileall -q -s $staging -p $snapshots/$commit $staging 2>&1 || print -rn -- '|failed') || true
  [[ $compiled != *'|failed' ]] || problems+=$(print -r -- ${compiled%'|failed'}) || true
  if [[ -n $problems ]]; then
    rm -rf $staging
    problems=${${problems//$staging\//}//$snapshots\/$commit\//}
    mkdir -p ${failure:h}
    print -r -- $commit$'\n'$problems > $failure.new
    mv $failure.new $failure
    print -u2 -r -- $problems
    print -u2 "repo-snapshot: $name commit ${commit:0:8} has a syntax error, so it doesn't go live and the snapshot stays on the last commit that built"
    exit 1
  fi
  mv $staging $snapshots/$commit
fi
if [[ ${live[1]:-} != $commit ]]; then
  ln -sfh $commit $snapshots/.current-next
  mv -fh $snapshots/.current-next $snapshots/current
  if (( $#live )); then
    ln -sfh ${live[1]} $snapshots/.previous-next
    mv -fh $snapshots/.previous-next $snapshots/previous
  fi
fi
rm -f $failure
if (( ${changed[(Ie).codex/hooks/global.json]} && $+commands[codex] )); then
  $snapshots/current/scripts/sync/trust-codex-hooks.py || true
fi
previous=()
zstat -L -A previous +link $snapshots/previous 2>/dev/null || previous=()
for snapshot in $snapshots/*(N/); do
  [[ ${snapshot:t} == $commit || ${snapshot:t} == ${previous[1]:-} ]] && continue
  if zsystem flock -t 0 -f unused $snapshot/.in-use 2>/dev/null; then
    rm -rf $snapshot
    zsystem flock -u $unused
  fi
done
