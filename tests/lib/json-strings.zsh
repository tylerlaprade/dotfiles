json_strings() {
  reply=("${@//\\/\\\\}")
  reply=("${reply[@]//\"/\\\"}")
  reply=("${reply[@]//$'\n'/\\n}")
  reply=("${reply[@]//$'\t'/\\t}")
  reply=("\"${^reply[@]}\"")
}
