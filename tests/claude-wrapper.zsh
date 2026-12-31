#!/bin/zsh
set -u

repo_root=${0:A:h:h}
source "$repo_root/tests/lib/output-and-status.zsh"
fixture=$(mktemp -d /tmp/claude-wrapper-test.XXXXXX)
trap 'rm -rf "$fixture"' EXIT
mkdir -p "$fixture/bin"

wrapper=$(awk '/^claude\(\) \{/ { copying=1 } copying { print } copying && /^}$/ { exit }' "$repo_root/.zshrc")
[[ -n $wrapper ]] || exit 1
wrapper=${wrapper//\/tmp\/claude-/$fixture/claude-}
wrapper=${wrapper//\$HOME/$fixture}
wrapper=${wrapper//\~\//$fixture/}
print -r -- "$wrapper" > "$fixture/wrapper.zsh"

for signing_command in git gpg gpg-connect-agent gpgconf; do
    print -rl -- '#!/bin/sh' \
        'printf "unexpected signing setup\n" >> "$WRAPPER_CALLS"' \
        'exit 90' > "$fixture/bin/$signing_command"
done
print -rl -- '#!/bin/sh' \
    'printf "arg:%s\n" "$@" >> "$WRAPPER_CALLS"' \
    '[ -z "${CLAUDE_CODE_AUTO_COMPACT_WINDOW:-}" ] || printf "window:%s\n" "$CLAUDE_CODE_AUTO_COMPACT_WINDOW" >> "$WRAPPER_CALLS"' \
    'IFS= read -r input || input=' \
    'printf "%s\n" "$input"' \
    'exit 7' > "$fixture/bin/claude"
chmod +x "$fixture/bin/"*

run_wrapper() {
    : > "$fixture/calls"
    WRAPPER_CALLS="$fixture/calls" \
        PATH="$fixture/bin:$PATH" /bin/zsh -f -c 'unset CLAUDE_CODE_AUTO_COMPACT_WINDOW; source "$1"; shift; claude "$@"' \
        wrapper-test "$fixture/wrapper.zsh" "$@" <<< 'sample input' > "$fixture/stdout" 2> "$fixture/stderr"
    local result=$?
    [[ $result == 7 ]] || { print -u2 -- "Expected Claude's exit 7, got $result"; exit 1; }
    [[ $(<"$fixture/calls") != *'unexpected signing setup'* ]] || exit 1
    [[ $(<"$fixture/stdout") == 'sample input' ]] || exit 1
    [[ ! -s "$fixture/stderr" ]] || exit 1
}

run_wrapper
[[ $(<"$fixture/calls") == 'arg:--allow-dangerously-skip-permissions' ]] || exit 1

run_wrapper --resume sample-session 'sample prompt'
[[ $(<"$fixture/calls") == $'arg:--allow-dangerously-skip-permissions\narg:--resume\narg:sample-session\narg:sample prompt' ]] || exit 1

run_wrapper -p 'sample prompt'
[[ $(<"$fixture/calls") == $'arg:--allow-dangerously-skip-permissions\narg:-p\narg:sample prompt' ]] || exit 1

mkdir -p "$fixture/.local/state/agents/bossman-deputies"
print -rl -- '{"session":"lead-session","spawner":{"name":"Bossman Pro"}}' \
    '{"session":"worker-session","worker":true,"spawner":{"name":"Bossman Pro"}}' \
    > "$fixture/.local/state/agents/spawned-sessions.jsonl"
print -r -- '{"session":"remote-worker","worker":true,"spawner":{"name":"Queen"}}' \
    > "$fixture/.local/state/agents/bossman-deputies/queen.spawns.jsonl"

leads=$fixture/.local/share/agents/current/bossman/bin/leads
mkdir -p "${leads:h}"
print -rl -- '#!/bin/sh' \
    'case "$1 $2" in' \
    '"identity phone-worker") echo "{\"name\":\"Playroom\"}" ;;' \
    '"identity lead-worker") echo "{\"name\":\"Hermit\"}" ;;' \
    '"identity "*) echo "{\"name\":null}" ;;' \
    '"on-phone Playroom" | "on-phone Hermit" | "is-lead Hermit") ;;' \
    '*) exit 1 ;;' \
    'esac' > "$leads"
chmod +x "$leads"
print -rl -- '{"session":"phone-worker","worker":true,"spawner":{"name":"Bossman Pro"}}' \
    '{"session":"lead-worker","worker":true,"spawner":{"name":"Bossman Pro"}}' \
    >> "$fixture/.local/state/agents/spawned-sessions.jsonl"

for expected launch in 550000 '--resume phone-worker' 550000 '--session-id worker-session -n Playroom' 550000 '--session-id worker-session --name=Playroom' \
    300000 '--resume phone-worker -n Other' 300000 '--session-id phone-worker'; do
    run_wrapper ${=launch}
    [[ $(<"$fixture/calls") == *$'\nwindow:'$expected ]] || { print -u2 -- "No $expected window for $launch"; exit 1; }
done

run_wrapper --resume worker-session
[[ $(<"$fixture/calls") == $'arg:--allow-dangerously-skip-permissions\narg:--settings\narg:{"remoteControlAtStartup":false}\narg:--resume\narg:worker-session\nwindow:300000' ]] || exit 1

for launch in '--session-id worker-session' '--resume=worker-session' '-r worker-session' '--resume remote-worker'; do
    run_wrapper ${=launch}
    [[ $(<"$fixture/calls") == *$'\nwindow:300000' ]] || { print -u2 -- "No worker window for $launch"; exit 1; }
    [[ $launch == --session-id* || $(<"$fixture/calls") == *remoteControlAtStartup* ]] || { print -u2 -- "Remote Control would turn on for $launch"; exit 1; }
    [[ $launch != --session-id* || $(<"$fixture/calls") != *remoteControlAtStartup* ]] || { print -u2 -- "spawn-session's setting was repeated for $launch"; exit 1; }
done

for launch in '--resume lead-worker' '--session-id worker-session -n Hermit' '--session-id worker-session --name=Hermit'; do
    run_wrapper ${=launch}
    [[ $(<"$fixture/calls") != *window:* ]] || { print -u2 -- "A worker window for a lead started with $launch"; exit 1; }
done

for launch in '--resume lead-session' '--resume unrecorded-session' '-c'; do
    run_wrapper ${=launch}
    [[ $(<"$fixture/calls") != *window:* ]] || { print -u2 -- "A worker window for $launch"; exit 1; }
    [[ $(<"$fixture/calls") != *remoteControlAtStartup* ]] || { print -u2 -- "Remote Control was set for $launch"; exit 1; }
done

mkdir -p "$fixture/.local/share/agents/current/ended"
print -r -- 'Tyler ended this one.' > "$fixture/.local/share/agents/current/ended/ended-session"
for launch in '--resume ended-session' '--resume=ended-session' '-r ended-session'; do
    : > "$fixture/calls"
    output_and_status env WRAPPER_CALLS="$fixture/calls" PATH="$fixture/bin:$PATH" /bin/zsh -f -c 'source "$1"; shift; claude "$@"' \
        wrapper-test "$fixture/wrapper.zsh" ${=launch}
    [[ $code == 1 && $output == 'claude: not resumed. Tyler ended this one.' && ! -s "$fixture/calls" ]] ||
        { print -u2 -- "An ended session started with $launch"; exit 1; }
done

print "Passed bare, resumed, and print launches without signing setup, a worker window only for a recorded worker, a larger one when Tyler's phone lists it, a lead's own for a lead, and no resume of an ended session."
