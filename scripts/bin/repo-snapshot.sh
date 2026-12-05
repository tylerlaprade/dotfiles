#!/bin/zsh
# repo-snapshot NAME — extracts the last commit of ~/Code/NAME into ~/.local/share/NAME/<commit> and points
# ~/.local/share/NAME/current at it, so what runs from there runs committed code only, and an edit goes live when it is
# committed. It serves agents, whose hooks, watchers and launch agents run from its snapshot (~/Code/agents/
# lib/snapshot.py says how), and dotfiles, whose executables do: the scripts/bin on PATH and the hooks, status line and
# launch agent programs the sync links. Git runs it after each commit, merge, rewrite and checkout in either repo
# (.config/git/NAME.gitconfig), and the daily sync runs it too, which gives a new Mac its first snapshots. It runs from
# the working tree itself, since something has to build the first snapshot.
#
# It precompiles the snapshot's Python, so the first run after a commit pays no compile time. A commit whose Python
# fails to compile never goes live: the snapshot stays on the last commit that did, the commit's output says why, and
# ~/.local/state/repo-snapshot/NAME.failed holds that commit and the compile error, for the stuck scan to report on
# each Mac until a later commit builds.
# It keeps the commit current before this one as previous, for a hook that started just before the switch, and removes
# any older snapshot once no process holds a lock on its .in-use file, as each long-running process from a snapshot
# does. To run the working tree again at once, as when a committed hook breaks every session, point current at it:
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
commit=$(git -C $repository rev-parse HEAD)
if [[ ! -d $snapshots/$commit ]]; then
  staging=$(mktemp -d $snapshots/.staging-XXXXXX)
  git -C $repository archive --format=tar $commit | tar -x -C $staging
  : > $staging/.in-use
  if ! compiled=$(/opt/homebrew/bin/python3 -I -m compileall -q -s $staging -p $snapshots/$commit $staging 2>&1); then
    rm -rf $staging
    compiled=${${compiled//$staging\//}//$snapshots\/$commit\//}
    mkdir -p ${failure:h}
    print -r -- $commit$'\n'$compiled > $failure.new
    mv $failure.new $failure
    print -u2 -r -- $compiled
    print -u2 "repo-snapshot: $name's commit ${commit:0:8} has Python that doesn't compile, so the snapshot stays on the last one that did"
    exit 1
  fi
  mv $staging $snapshots/$commit
fi
before=()
zstat -L -A before +link $snapshots/current 2>/dev/null || before=()
if [[ ${before[1]:-} != $commit ]]; then
  ln -sfh $commit $snapshots/.current-next
  mv -fh $snapshots/.current-next $snapshots/current
  if (( $#before )); then
    ln -sfh ${before[1]} $snapshots/.previous-next
    mv -fh $snapshots/.previous-next $snapshots/previous
  fi
fi
rm -f $failure
previous=()
zstat -L -A previous +link $snapshots/previous 2>/dev/null || previous=()
for snapshot in $snapshots/*(N/); do
  [[ ${snapshot:t} == $commit || ${snapshot:t} == ${previous[1]:-} ]] && continue
  if zsystem flock -t 0 -f unused $snapshot/.in-use 2>/dev/null; then
    rm -rf $snapshot
    zsystem flock -u $unused
  fi
done
