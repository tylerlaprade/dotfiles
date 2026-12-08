#!/bin/bash
# Usage: cw-workspace.sh stop|end FOLDER, as the Stop hook (stop) of Claude Code and Codex, and Claude Code's SessionEnd hook
# (end), for a session whose folder is a cw workspace. Each hook's command tests that on builtins before it starts
# this, so no other session's turn starts a process here: a workspace's root holds a .git file naming its git folder,
# where cw keeps cw.json.
# stop lets a turn end when there are no unlanded commits or cw records an active land hold. Otherwise it blocks the first stop with
# that newest unlanded commit, naming the commits that haven't landed and how the last land failed, and tells the
# session to land them with `cw land`. A later stop with the same newest commit still unlanded goes through and
# records the session in ~/.local/state/agents/cw-unlanded, and the stuck scan of the session's lead reports it there,
# so a lead deals with it that hour. A stop with nothing left to land drops the session's record.
# end runs `cw remove` as Claude Code exits, which keeps the workspace while it holds work, or while another process
# is inside; the stuck scan reports a kept workspace that has work in it and no session. A /clear or /resume ends the
# session but not Claude Code, whose process is still inside, so those keep the workspace.
set -euo pipefail
# Claude Code and Codex both read a hook's exit 2 as blocking the stop, so a failure exits 1 instead.
trap 'exit 1' ERR

input=$(cat)
root=${2:?workspace folder}
cw=$HOME/.cargo/bin/cw
records=$HOME/.local/state/agents/cw-unlanded
session=$(jq -r '.session_id' <<<"$input")
record=$records/$session.json
blocked=$records/$session.blocked

case ${1:-} in
  stop)
    status=$("$cw" -C "$root" status --json)
    newest=$(jq -r 'if (.land_hold | type) == "string" then "" else .unlanded[0].sha // "" end' <<<"$status")
    if [[ -z $newest ]]; then
      rm -f "$record" "$blocked"
      exit 0
    fi
    mkdir -p "$records"
    # Not stop_hook_active: Claude Code also sets it on a turn a hook started, such as a spawn-session brief.
    if [[ ! -f $blocked || $(<"$blocked") != "$newest" ]]; then
      printf '%s\n' "$newest" >"$blocked"
      jq '{decision: "block", reason: ([
        "This cw workspace has commits that are not landed yet:",
        (.unlanded[] | "- \(.sha[0:12]) \(.subject)"),
        (.land_error // empty | "The last land failed at its \(.step) step: \(.message)"),
        "Land them with `cw land` before your turn ends. If the land is deliberately on hold, record why with `cw hold <reason>`. If the land fails, fix what it reports and land again. If you cannot land them, end your turn and your lead will be told."
      ] | join("\n"))}' <<<"$status"
      exit 0
    fi
    jq -n --arg session "$session" --arg folder "$root" '{session: $session, folder: $folder}' >"$record"
    ;;
  end)
    reason=$(jq -r '.reason' <<<"$input")
    case $reason in
      clear | resume) exit 0 ;;
      logout | prompt_input_exit | other) ;;
      *)
        echo "cw-workspace: SessionEnd reason $reason has no handling, so $root stays" >&2
        exit 1
        ;;
    esac
    rm -f "$blocked"
    "$cw" -C "$root" remove || (($? == 3))
    ;;
  *)
    echo "usage: cw-workspace.sh stop|end FOLDER" >&2
    exit 1
    ;;
esac
