#!/bin/bash
# Brings every installed tool to its latest release: Homebrew and what it installed, Rust, the crates cargo installed,
# uv's tools, Bun, and the agent CLIs through their own updaters. It installs nothing new; install.sh does that. Each
# updater runs under keep-shell-files.sh. Run by install.sh and by the daily sync. Ends with each updater that failed
# and its last lines on stderr, and exits 1 if any did.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
	set -uo pipefail

	_source="${BASH_SOURCE[0]}"
	while [[ -L "$_source" ]]; do
		_source="$(readlink "$_source")"
	done
	DOTFILES="$(cd "$(dirname "$_source")/../.." && pwd)"
	export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.opencode/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
	# Homebrew asks nothing; a cask that needs sudo fails here and is listed.
	export NONINTERACTIVE=1

	failed=()
	printed=$(mktemp)
	trap 'rm -f "$printed"' EXIT
	record_failure() {
		failed+=("$1"$'\n'"$(tr '\r' '\n' <"$printed" | grep -v '^[[:space:]]*$' | tail -n 5 | cut -c 1-300 | sed 's/^/    /')")
	}
	session_guard_path=$(command -v session-guard) || session_guard_path=
	session_guard_before=
	if [[ -n "$session_guard_path" ]]; then
		session_guard_before=$(stat -Lf '%d:%i:%m:%z' "$session_guard_path") || failed+=("Session recovery: could not inspect $session_guard_path before updating")
	fi
	upgrade() {
		local name=$1
		shift
		command -v "$1" >/dev/null 2>&1 || return 0
		echo "--- $name: $*"
		"$DOTFILES/scripts/setup/keep-shell-files.sh" "$name" "$@" 2>&1 | tee "$printed" || record_failure "$name: $*"
	}

	upgrade "Homebrew" brew update --quiet
	# The upgrade replaces libraries under the programs using them, as it did libllhttp under a node test run,
	# so it runs alone, holding back each heavy job
	# that arrives until it ends. While a heavy job runs, heavy leaves it pending, says since when and when it last ran,
	# and exits 75, which is not a failure: the next heavy job to end with none other running or waiting starts it, and
	# logs it to ~/Library/Logs/heavy.log.
	if command -v brew >/dev/null 2>&1; then
		upgrade "Homebrew trust" env DOTFILES_DIR="$DOTFILES" "$DOTFILES/scripts/sync/trust-brew-taps.sh"
		echo "--- Homebrew packages: brew upgrade --yes --no-quit"
		brew_upgrade=("$DOTFILES/scripts/bin/heavy" --alone --pending "$DOTFILES/scripts/setup/keep-shell-files.sh" "Homebrew packages"
			env HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS=1 brew upgrade --yes --no-quit)
		if [[ -x "$HOME/Applications/Dotfiles Settings Sync.app/Contents/MacOS/DotfilesSettingsSync" ]]; then
			upgrade "Settings sync app" "$DOTFILES/scripts/bin/heavy" "$DOTFILES/scripts/setup/install-settings-sync.sh"
			launcher=("$DOTFILES/scripts/sync/run-in-settings-sync-app.sh" exec /usr/bin/env "PATH=$PATH" NONINTERACTIVE=1)
			brew_upgrade=("${launcher[@]}" "HEAVY_PENDING_LAUNCHER=$(printf '%q ' "${launcher[@]}")" "${brew_upgrade[@]}")
		fi
		"${brew_upgrade[@]}" 2>&1 | tee "$printed"
		case ${PIPESTATUS[0]} in
		0 | 75) ;;
		*) record_failure "Homebrew packages: brew upgrade --yes --no-quit" ;;
		esac
	fi
	upgrade "Rust" rustup update
	if command -v cargo-install-update >/dev/null 2>&1; then
		upgrade "Cargo crates" "$DOTFILES/scripts/bin/heavy" cargo install-update --all
		if installed=$(cargo install --list); then
			while read -r crate version source <&3; do
				[[ $version == v* && $source == "("*"#"*"):" ]] || continue
				repo="https://github.com/tylerlaprade/$crate"
				if [[ ($crate == session-guard || $crate == cw) && $source == "($repo#"* ]]; then
					CARGO_NET_GIT_FETCH_WITH_CLI=true upgrade "$crate" "$DOTFILES/scripts/bin/heavy" cargo install --git "$repo"
				else
					upgrade "$crate" "$DOTFILES/scripts/bin/heavy" cargo install-update --git "$crate"
					if git_errors=$(grep -F 'git error:' "$printed"); then
						failed+=("$crate: $git_errors")
					fi
				fi
			done 3<<<"$installed"
		else
			failed+=("Cargo crates: could not list installed tools")
		fi
	fi
	session_guard_rebuilt=0
	if [[ -n "$session_guard_path" ]]; then
		if session_guard_after=$(stat -Lf '%d:%i:%m:%z' "$session_guard_path"); then
			[[ "$session_guard_after" == "$session_guard_before" ]] || session_guard_rebuilt=1
		else
			failed+=("Session recovery: could not inspect $session_guard_path after updating")
		fi
	fi
	if [[ $session_guard_rebuilt -eq 1 ]]; then
		# macOS knows a launch agent by its program's signature, and cargo signs each build ad hoc with a new one, so an
		# unsigned rebuild of session-guard's daemon shows as a newly added background item.
		echo "--- Session recovery signature: codesign $session_guard_path"
		session_guard_signed="$session_guard_path.signed"
		if ! { cp "$session_guard_path" "$session_guard_signed" &&
			codesign --force --sign "Developer ID Application" --identifier com.tylerlaprade.session-guard \
				"$session_guard_signed" 2>&1 && mv -f "$session_guard_signed" "$session_guard_path"; }; then
			rm -f "$session_guard_signed"
			failed+=("Session recovery: could not sign $session_guard_path with the Developer ID")
		fi
	fi
	upgrade "uv tools" uv tool upgrade --all
	upgrade "Bun" bun upgrade
	upgrade "Claude Code" claude update
	upgrade "Codex" codex update
	if command -v muse >/dev/null 2>&1; then
		upgrade "Muse Code" env MUSE_SYNC_UPDATE=1 muse --version
	fi
	upgrade "Grok" grok update
	upgrade "Antigravity" agy update
	upgrade "OpenCode" opencode upgrade
	if [[ $session_guard_rebuilt -eq 1 ]]; then
		upgrade "Session recovery" session-guard install-hooks
	fi

	if [[ ${#failed[@]} -gt 0 ]]; then
		echo "These upgrades failed, each shown with its last lines:" >&2
		printf '  %s\n' "${failed[@]}" >&2
		exit 1
	fi
	exit
}
