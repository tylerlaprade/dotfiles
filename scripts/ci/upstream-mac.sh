#!/bin/bash
# Usage: upstream-mac.sh ROLE
#
# Sets up this runner as a new Mac of ROLE for real, from today's Homebrew packages, installers and downloads, runs
# install.sh again, and runs the tests that need real third-party programs. It writes what happened to
# $RUNNER_TEMP/upstream/ROLE for upstream-report.py: each run's log and exit status, what the second run changed, and
# each Brewfile entry still missing afterward with what brew says when it installs that entry alone. It exits 0 once it
# has looked, whatever it found, so the report decides what the run means.
{
set -uo pipefail

role=${1:?Usage: upstream-mac.sh ROLE}
repo=$(cd "${0%/*}/../.." && pwd -P)
found=${RUNNER_TEMP:?}/upstream/$role
dotfiles=$HOME/Code/dotfiles

run() {
  local name=$1
  shift
  echo "::group::$name"
  "$@" 2>&1 | tee "$found/$name.log"
  printf '%s\n' "${PIPESTATUS[0]}" >"$found/$name.status"
  echo "::endgroup::"
}

look_for_missing_entries() {
  local file kind name flag error
  for file in "$dotfiles/Brewfile" "$dotfiles/Brewfile.$role"; do
    [[ -f $file ]] || continue
    while read -r kind name _; do
      name=${name//\"/}
      case $kind in
        brew) flag=--formula ;;
        cask) flag=--cask ;;
        *) continue ;;
      esac
      brew list "$flag" "$name" &>/dev/null </dev/null && continue
      # Under GitHub Actions brew words its errors as annotations; without GITHUB_ACTIONS it says what it says on a Mac.
      error=$(env -u GITHUB_ACTIONS brew install "$flag" "$name" 2>&1 </dev/null | grep -E 'Error|error|failed' | tr '\t\n' '  ')
      printf '%s\t%s\t%s\n' "$kind" "$name" "${error:-brew installed it alone, after install.sh had not}" >>"$found/missing.tsv"
    done <"$file"
  done
}

mkdir -p "$found" "$HOME/Code"
: >"$found/missing.tsv"
cp -R "$repo" "$dotfiles"
host=$(scutil --get LocalHostName)
sudo scutil --set HostName "$host"
# A new Mac's line in machines.conf is committed before its setup, as NEW-MAC.md says. Its ci marks the runner as no
# Mac of Tyler's: the settings syncs give it the repo's settings and carry none of its own into the repo.
printf '%s   %s   ci\n' "$host" "$role" >>"$dotfiles/scripts/setup/machines.conf"
GIT_AUTHOR_NAME="github-actions[bot]" GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com" \
  GIT_COMMITTER_NAME="github-actions[bot]" GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com" \
  git -C "$dotfiles" commit --quiet -m "Give this runner the $role role" scripts/setup/machines.conf

run first-run "$dotfiles/bootstrap.sh"
"$dotfiles/scripts/setup/setup-state.sh" >"$found/before.txt"
run second-run "$dotfiles/install.sh"
"$dotfiles/scripts/setup/setup-state.sh" >"$found/after.txt"
diff -u "$found/before.txt" "$found/after.txt" >"$found/second-run.diff"
homebrew_env=$(/opt/homebrew/bin/brew shellenv)
eval "$homebrew_env"
look_for_missing_entries
run third-party "$dotfiles/scripts/ci/run-tests.sh" --third-party
exit 0
}
