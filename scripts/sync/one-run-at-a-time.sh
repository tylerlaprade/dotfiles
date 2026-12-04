#!/bin/bash
# The daily sync and setup-state.sh source this first, and install.sh runs each of its steps that does what a sync does
# through it, so they take turns: they upgrade and link the same tools and write the same settings, and install.sh
# starts the daily sync's job, which runs at load, as it ends.
# Sourced, it runs the calling script again under lockf, and what that run starts holds the same lock, so its own
# steps do not wait. Run as `one-run-at-a-time.sh COMMAND...`, it runs only COMMAND under the lock, so install.sh holds
# the lock for those steps alone and never while it waits on Tyler at a sudo prompt, a sign-in or a permission switch.
run_lock="$HOME/.local/state/dotfiles-run.lock"
take_turn() {
  mkdir -p "${run_lock%/*}"
  /usr/bin/lockf -k -t 0 "$run_lock" true 2>/dev/null || echo "Waiting for install.sh or the daily sync, which is running, to finish..." >&2
  DOTFILES_RUN_LOCKED=1 exec /usr/bin/lockf -k "$run_lock" "$@"
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  [[ -n ${DOTFILES_RUN_LOCKED:-} ]] && exec "$@"
  take_turn "$@"
elif [[ -z ${DOTFILES_RUN_LOCKED:-} ]]; then
  take_turn "$0" "$@"
fi
