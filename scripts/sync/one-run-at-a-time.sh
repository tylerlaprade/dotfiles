# shellcheck shell=bash
# Sourced first by install.sh, the daily sync and setup-state.sh, so only one of them runs at a time: they upgrade and
# link the same tools, and install.sh starts the daily sync's job, which runs at load, as it ends. The first source
# runs the calling script again under lockf, and what it starts holds the same lock, so its own syncs do not wait.
if [[ -z ${DOTFILES_RUN_LOCKED:-} ]]; then
  run_lock="$HOME/.local/state/dotfiles-sync/run.lock"
  mkdir -p "${run_lock%/*}"
  /usr/bin/lockf -k -t 0 "$run_lock" true 2>/dev/null || echo "Waiting for install.sh or the daily sync, which is running, to finish..." >&2
  DOTFILES_RUN_LOCKED=1 exec /usr/bin/lockf -k "$run_lock" "$0" "$@"
fi
