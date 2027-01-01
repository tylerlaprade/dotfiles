#!/bin/bash
{
	set -uo pipefail

	outdated_self_updating_apps() {
		local casks outdated
		outdated=$(brew outdated --cask --greedy-auto-updates --quiet) || return
		[[ -n $outdated ]] || return 0
		casks=$(brew info --cask --json=v2 --installed) || return
		jq -r --arg outdated "$outdated" '
			($outdated | split("\n")) as $names
			| .casks[]
			| select(.auto_updates and (.token | IN($names[])))
			| .token as $token
			| .artifacts[]
			| select(.app)
			| [$token, .target // "/Applications/\(.app[0])"]
			| @tsv' <<<"$casks"
	}

	only_closed() {
		local token app identifier
		while IFS=$'\t' read -r token app; do
			[[ -O $app ]] || continue
			identifier=$(/usr/bin/plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist") || continue
			pgrep -qf -- "$app/Contents/|$identifier" || printf '%s\t%s\n' "$token" "$app"
		done
	}

	tokens() {
		cut -f 1 | sort -u
	}

	status=0
	HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS=1 brew upgrade --yes --no-quit || status=$?

	apps=$(outdated_self_updating_apps) || exit 1
	closed=$(only_closed <<<"$apps")
	if [[ -n $closed ]]; then
		tokens <<<"$closed" | xargs brew fetch --cask || status=1
		closed=$(only_closed <<<"$closed")
	fi
	if [[ -n $closed ]]; then
		tokens <<<"$closed" | xargs brew upgrade --cask --yes --no-quit || status=1
	fi
	exit "$status"
}
