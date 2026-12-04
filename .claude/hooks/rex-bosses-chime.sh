#!/bin/bash
# Usage: rex-bosses-chime.sh stop|resume, as Claude Code's Stop hook (stop) and its PreToolUse hook for the tools
# that open a dialog, AskUserQuestion and ExitPlanMode (resume).
# It hands a tab in Rex's Bosses session to rex-bosses-chime.lua beside it, which keeps that tab's done chime for the
# turns that answer Tyler. Every other tab, and every session outside Rex, exits here on builtins:
# rex-mute-workers.lua lists the Bosses panes in ~/.local/state/agents/rex-bosses-chime/bosses, and a pane's .muted mark there
# means it needs resuming. It never exits 2, which would make Claude Code block the turn.

state_dir=$HOME/.local/state/agents/rex-bosses-chime
[[ -n $REX_BLOCK && -r $state_dir/bosses ]] || exit 0
IFS= read -r -d '' bosses < "$state_dir/bosses"
[[ $bosses == *"$REX_BLOCK"* ]] || exit 0
[[ $1 == resume && ! -e $state_dir/${REX_BLOCK#block:}.muted ]] && exit 0
rex 'do' --autostart=false --timeout 5s "${BASH_SOURCE[0]%.sh}.lua" action="$1" || exit 1
