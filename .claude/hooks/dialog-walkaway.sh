#!/bin/zsh -f
typing_protocol=2
if [[ ${1:-} == --typing-protocol ]]; then
  exec "$HOME/.local/share/agents/current/bossman/bin/dialogs" --typing-protocol
fi
setopt extendedglob
state=$HOME/.local/state/agents
dialogs=($state/claude-dialogs/*.json(N))
marker=$state/agent-typed/${REX_BLOCK#block:}
recipient=$PPID
[[ ${1:-} != codex ]] || recipient=${CODEX_THREAD_ID:-$PPID}
pending=$state/scan-ready/$recipient
(( $#dialogs )) || [[ -f $marker || -s $pending ]] || exit 0
IFS= read -r -d '' input
hint=
[[ -f $marker ]] && hint=$(<$marker)
if [[ ${1:-auto} == auto ]]; then
  exec "$HOME/.local/share/agents/current/bossman/bin/dialogs" submitted auto "${REX_BLOCK:-}" "$PPID" "$hint" <<< "$input"
fi
if (( $#dialogs )) || [[ -f $marker ]]; then
  $HOME/.local/share/agents/current/bossman/bin/dialogs submitted "$1" "${REX_BLOCK:-}" "$PPID" "$hint" <<< "$input" > /dev/null 2>&1 &!
fi
if [[ -s $pending ]]; then
  exec "$HOME/.local/share/agents/current/bossman/bin/scan-carry" <<< "$input"
fi
