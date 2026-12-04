#!/bin/zsh -f
# Usage: dialog-walkaway.sh, as the UserPromptSubmit hook of Claude Code, Codex and Grok.
# Tells ~/Code/agents/bossman/bin/dialogs that Tyler typed into this session, so that a question dialog he left in
# another session, on either Mac, can become a card on his phone queue. It runs on every prompt: with no dialog
# recorded on this Mac it exits on builtins, and otherwise it hands the work to dialogs, detached, so the prompt never
# waits. A prompt the harness wrote, such as another session's message or a task notification, starts with "<" and
# isn't his; text he pasted starts with "<pasted_content" and is.
setopt extendedglob
dialogs=(${TMPDIR%/}/claude-dialogs/*.json(N))
(( $#dialogs )) || exit 0
IFS= read -r -d '' input
[[ $input == *'"prompt":'[[:space:]]#'"<'* && $input != *'"prompt":'[[:space:]]#'"<pasted_content'* ]] && exit 0
[[ $input == *'"session_id":'[[:space:]]#'"'(#b)([^\"]##)'"'* ]] || exit 0
$HOME/Code/agents/bossman/bin/dialogs typed $match[1] ${REX_BLOCK:-} < /dev/null > /dev/null 2>&1 &!
