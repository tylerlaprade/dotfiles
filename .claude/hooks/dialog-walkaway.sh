#!/bin/zsh -f
# Usage: dialog-walkaway.sh, as the UserPromptSubmit hook of Claude Code, Codex and Grok.
# Tells ~/Code/agents/bossman/bin/dialogs that Tyler typed into this session, so that a question dialog he left in
# another session, on either Mac, can become a card on his phone queue. It runs on every prompt: with no dialog
# recorded on this Mac it exits on builtins, and otherwise it hands the work to dialogs, detached, so the prompt never
# waits. A prompt the harness wrote, such as another session's message or a task notification, starts with "<" and
# isn't his; text he pasted starts with "<pasted_content" and is. Nor is a line an agent typed into this terminal with
# bin/type-text, which leaves a marker naming the terminal and the line; the marker is read once and removed. The
# agent's own pid and transcript go to dialogs, which drops a prompt a script gave a headless run.
setopt extendedglob
state=$HOME/.local/state/agents
dialogs=($state/claude-dialogs/*.json(N))
(( $#dialogs )) || exit 0
IFS= read -r -d '' input
[[ $input == *'"prompt":'[[:space:]]#'"<'* && $input != *'"prompt":'[[:space:]]#'"<pasted_content'* ]] && exit 0
marker=$state/agent-typed/${REX_BLOCK#block:}
if [[ -n ${REX_BLOCK:-} && -e $marker ]]; then
  typed=$(<$marker)
  zmodload -F zsh/files b:zf_rm
  zf_rm -f $marker
  [[ $input == *'"prompt":'[[:space:]]#"$typed"* ]] && exit 0
fi
[[ $input == *'"session_id":'[[:space:]]#'"'(#b)([^\"]##)'"'* ]] || exit 0
session=$match[1]
transcript=
[[ $input == *'"transcript'(_path|Path)'":'[[:space:]]#'"'(#b)([^\"]##)'"'* ]] && transcript=$match[1]
$HOME/.local/share/agents/current/bossman/bin/dialogs typed $session "${REX_BLOCK:-}" $PPID "$transcript" < /dev/null > /dev/null 2>&1 &!
