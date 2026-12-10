#!/bin/zsh -f
typing_protocol=2
if [[ ${1:-} == --typing-protocol ]]; then
  exec "$HOME/.local/share/agents/current/bossman/bin/dialogs" --typing-protocol
fi
setopt extendedglob
state=$HOME/.local/state/agents
dialogs=($state/claude-dialogs/*.json(N))
marker=$state/agent-typed/${REX_BLOCK#block:}
(( $#dialogs )) || [[ -f $marker ]] || exit 0
IFS= read -r -d '' input
hint=
[[ -f $marker ]] && hint=$(<$marker)
if [[ ${1:-auto} == auto ]]; then
  exec "$HOME/.local/share/agents/current/bossman/bin/dialogs" submitted auto "${REX_BLOCK:-}" "$PPID" "$hint" <<< "$input"
fi
$HOME/.local/share/agents/current/bossman/bin/dialogs submitted "$1" "${REX_BLOCK:-}" "$PPID" "$hint" <<< "$input" > /dev/null 2>&1 &!
