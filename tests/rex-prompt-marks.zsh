#!/bin/zsh
set -eu

repo_root=${0:A:h:h}
block=$(awk '/^if \[\[ \$TERM_PROGRAM == rex \]\]; then$/ { copying=1 } copying { print } copying && /^fi$/ { exit }' "$repo_root/.zshrc") || [[ -n $block ]]
[[ -n $block ]]

fixture=$(mktemp -d /tmp/rex-prompt-marks-test.XXXXXX) || [[ -d $fixture ]]
trap 'rm -f "$fixture/.zshrc"; rmdir "$fixture"' EXIT
print -r -- "$block" > "$fixture/.zshrc"

marks() {
    ZDOTDIR="$fixture" TERM_PROGRAM=$1 /bin/zsh -dic '_rex_marks_precmd; _rex_marks_preexec; false; _rex_marks_precmd; _rex_marks_line_init' </dev/null 2>/dev/null | od -An -tx1 | tr -d ' \n'
}

marks_hex="1b5d3133333b4107 1b5d3133333b4307 1b5d3133333b443b3107 1b5d3133333b4107 1b5d3133333b4207"
[[ $(marks rex) == ${(j::)${=marks_hex}} ]] || { print -u2 -- "Rex terminals lost their OSC 133 marks"; exit 1; }
[[ -z $(marks ghostty) ]] || { print -u2 -- "Other terminals got OSC 133 marks"; exit 1; }
print 'Passed 2 prompt-mark checks.'
