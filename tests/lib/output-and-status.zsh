output_and_status() {
  output=$("$@" 2>&1; print -rn -- "|$?")
  code=${output##*|}
  output=${output%|*}
  while [[ $output == *$'\n' ]]; do output=${output%$'\n'}; done
}
