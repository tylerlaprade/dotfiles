#!/bin/zsh
# agents-snapshot — extracts the last commit of ~/Code/agents into ~/.local/share/agents/<commit> and points
# ~/.local/share/agents/current at it, so hooks, the leads' watchers and launch agents run committed code only, and an
# edit goes live when it is committed (~/Code/agents/lib/snapshot.py says how they use it). Git runs it after each
# commit, merge, rewrite and checkout in that repo (.config/git/agents.gitconfig), and the daily sync runs it too,
# which gives a new Mac its first snapshot. It precompiles the snapshot's lib, so the first hook after a commit pays no
# compile time, keeps the commit current before this one as previous for a hook that started just before the switch,
# and removes any older snapshot once no process holds a lock on its .in-use file.
set -euo pipefail
zmodload zsh/system
repository=$HOME/Code/agents
snapshots=$HOME/.local/share/agents
mkdir -p $snapshots
: >> $snapshots/.lock
zsystem flock $snapshots/.lock
rm -rf $snapshots/.staging-*(N/)
commit=$(git -C $repository rev-parse HEAD)
if [[ ! -d $snapshots/$commit ]]; then
  staging=$(mktemp -d $snapshots/.staging-XXXXXX)
  git -C $repository archive --format=tar $commit | tar -x -C $staging
  : > $staging/.in-use
  /opt/homebrew/bin/python3 -I -m compileall -q -s $staging -p $snapshots/$commit $staging/lib
  mv $staging $snapshots/$commit
fi
zmodload zsh/stat
before=
zstat -L -A before +link $snapshots/current 2>/dev/null || before=()
if [[ ${before[1]:-} != $commit ]]; then
  ln -sfh $commit $snapshots/.current-next
  mv -fh $snapshots/.current-next $snapshots/current
  if (( $#before )); then
    ln -sfh ${before[1]} $snapshots/.previous-next
    mv -fh $snapshots/.previous-next $snapshots/previous
  fi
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
