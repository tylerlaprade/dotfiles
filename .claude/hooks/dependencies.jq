# The dependencies a manifest names, for the checks that a worker adds none without its lead's approval. Each list
# holds only third-party dependencies: a Cargo path or workspace-inherited one and an npm workspace:, file:, link: or
# portal: one name the project's own code, so a worker may add those, and a version bump keeps a name it already had.

def manifest_kind:
  sub(".*/"; "") as $name
  | if $name == "Cargo.toml" then "cargo"
    elif $name == "package.json" then "npm"
    elif $name == "pyproject.toml" then "pyproject"
    elif $name | test("^requirements[^/]*[.]txt$") then "requirements"
    elif $name == "Package.swift" then "swift"
    elif $name | test("^Brewfile(\\.[A-Za-z0-9_-]+)?$") then "brewfile"
    elif $name == "install-approvals.jsonl" then "approvals"
    else null end;

def cargo_dependencies:
  "(^|\\.)(dev-|build-)?dependencies" as $table_name
  | reduce (split("\n")[] | sub("\\s+#.*$"; "") | sub("^\\s+"; "") | sub("\\s+$"; "")) as $line ({table: "", named: null, found: {}};
      if $line | startswith("[") then
        (($line | capture("^\\[+\\s*(?<table>[^\\]]*?)\\s*\\]+")?.table) // "") as $table
        | .table = $table
        | if $table | test("\($table_name)\\.[^.]+$") then
            ($table | sub("^.*dependencies\\."; "") | gsub("[\"']"; "")) as $name | .named = $name | .found[$name] = true
          else .named = null end
      elif .named != null then
        if $line | test("^(path|workspace)\\s*=") then .found[.named] = false else . end
      elif (.table | test("\($table_name)$")) and ($line | test("^[\"']?[A-Za-z0-9_-]+[\"']?\\s*[.=]")) then
        ($line | capture("^[\"']?(?<name>[A-Za-z0-9_-]+)").name) as $name
        | .found[$name] = ($line | test("(^|[{,.\\s])(path|workspace)\\s*=") | not)
      else . end)
  | [.found | to_entries[] | select(.value) | .key];

def npm_dependencies:
  (try fromjson catch null) as $json
  | if ($json | type) != "object" then null
    else [$json | (.dependencies, .devDependencies, .peerDependencies, .optionalDependencies) | objects | to_entries[]
        | select((.value | type) != "string" or (.value | test("^(workspace|file|link|portal):") | not)) | .key] | unique end;

def swift_dependencies: [scan("\\.package\\s*\\(\\s*(?:name\\s*:\\s*\"[^\"]*\"\\s*,\\s*)?(?:url|id)\\s*:\\s*\"([^\"]+)\"") | .[0]] | unique;

def brewfile_entries: [splits("\n") | capture("^\\s*(brew|cask|tap|mas|vscode|whalebrew|go|cargo|uv|npm)\\s+[\"'](?<name>[^\"']+)[\"']")? | .name] | unique;

def python_name: ascii_downcase | gsub("[-_.]+"; "-");

def requirement_name: capture("^\\s*(?<name>[A-Za-z0-9][A-Za-z0-9._-]*)")?.name | python_name;

def without_strings: gsub("\"[^\"]*\"|'[^']*'"; "");

def array_requirements: [scan("(?:^|[\\[,])\\s*(?:\"([^\"]+)\"|'([^']+)')") | map(select(. != null))[0] | requirement_name];

def requirements_dependencies: [splits("\n") | select(test("^\\s*(#|-|$)") | not) | requirement_name] | unique;

def pyproject_dependencies:
  "^(project\\.optional-dependencies|dependency-groups)$" as $grouped_tables
  | "^tool\\.poetry\\.((dev-)?dependencies|group\\.[^.]+\\.dependencies)$" as $poetry_tables
  | reduce (split("\n")[] | sub("\\s+#.*$"; "") | sub("^\\s+"; "") | sub("\\s+$"; "")) as $line ({table: "", open: false, found: []};
      if .open then
        .found += ($line | array_requirements) | .open = ($line | without_strings | contains("]") | not)
      elif $line | startswith("[") then
        .table = ((($line | capture("^\\[+\\s*(?<table>[^\\]]*?)\\s*\\]+")?.table) // "") | gsub("[\"'\\s]"; ""))
      elif (.table | test($poetry_tables)) and ($line | test("^[\"']?[A-Za-z0-9][A-Za-z0-9._-]*[\"']?\\s*=")) then
        .found += [$line | capture("^[\"']?(?<name>[A-Za-z0-9][A-Za-z0-9._-]*)").name | python_name | select(. != "python")]
      elif (.table == "project" and ($line | test("^dependencies\\s*=")))
        or ((.table | test($grouped_tables)) and ($line | test("^[\"']?[A-Za-z0-9_.-]+[\"']?\\s*=\\s*\\[")))
        or (.table == "tool.uv" and ($line | test("^dev-dependencies\\s*="))) then
        ($line | sub("^[^=]*=\\s*"; "")) as $value
        | .found += ($value | array_requirements) | .open = ($value | without_strings | contains("]") | not)
      else . end)
  | .found | unique;

def dependencies($kind):
  if $kind == "cargo" then cargo_dependencies
  elif $kind == "npm" then npm_dependencies
  elif $kind == "swift" then swift_dependencies
  elif $kind == "brewfile" then brewfile_entries
  elif $kind == "pyproject" then pyproject_dependencies
  elif $kind == "requirements" then requirements_dependencies
  else error("no dependency reader for manifest kind \($kind)") end;

def loose_names($kind):
  [splits("\n") | if $kind == "npm" then capture("^\\s*\"(?<name>[^\"]+)\"\\s*:\\s*\"")?.name
    elif $kind == "cargo" then capture("^\\s*[\"']?(?<name>[A-Za-z0-9_-]+)[\"']?\\s*[.=]")?.name
    else empty end] | unique;

def added($kind; $before; $after):
  ($after | dependencies($kind)) as $now
  | ($before | dependencies($kind)) as $then
  | if $now == null then ($after | loose_names($kind)) - ($before | loose_names($kind))
    else $now - ($then // []) end;

def replaced($old; $new; $all):
  if $old == "" then $new
  elif $all then split($old) | join($new)
  else index($old) as $at | if $at == null then . else .[:$at] + $new + .[$at + ($old | length):] end end;

def patch_sections:
  reduce split("\n")[] as $line ([];
    if $line | test("^\\*\\*\\* (Add|Update|Delete) File: ") then
      . + [{path: ($line | sub("^\\*\\*\\* (Add|Update|Delete) File: "; "")), operation: ($line | capture("^\\*\\*\\* (?<operation>Add|Update|Delete)").operation), lines: []}]
    elif ($line | test("^\\*\\*\\* (Begin Patch|End Patch|End of File|Move to: )")) or length == 0 then .
    else .[-1].lines += [$line] end);

def hunks:
  reduce .[] as $line ([{old: [], new: []}];
    if $line | startswith("@@") then (if (.[-1].old + .[-1].new | length) > 0 then . + [{old: [], new: []}] else . end)
    elif $line | startswith("+") then .[-1].new += [$line[1:]]
    elif $line | startswith("-") then .[-1].old += [$line[1:]]
    else .[-1].old += [$line[1:]] | .[-1].new += [$line[1:]] end)
  | map(select((.old + .new | length) > 0));

def patched($before; $section):
  if $section.operation == "Add" then $section.lines | map(ltrimstr("+")) | join("\n")
  elif $section.operation == "Delete" then ""
  else
    reduce ($section.lines | hunks)[] as $hunk ({lines: ($before | split("\n")), at: 0, failed: false};
      . as $state
      | if $state.failed then .
        elif ($hunk.old | length) == 0 then .lines += $hunk.new
        else ([$state.lines | indices($hunk.old)[] | select(. >= $state.at)][0]) as $found
          | if $found == null then .failed = true
            else .lines = .lines[:$found] + $hunk.new + .lines[$found + ($hunk.old | length):] | .at = $found + ($hunk.new | length) end
        end)
    | if .failed then null else .lines | join("\n") end
  end;

def edited_manifests:
  (.tool_input // .toolInput // {}) as $edit
  | if ($edit.command | type) == "string" then $edit.command | patch_sections[] | .path
    else $edit.file_path // $edit.path // $edit.target_file // empty end
  | select(manifest_kind != null)
  | [., manifest_kind] | @tsv;

def added_by_edit($path; $before; $kind):
  (.tool_input // .toolInput // {}) as $edit
  | (if ($edit.command | type) == "string" then
      reduce ($edit.command | patch_sections[] | select(.path == $path)) as $section ($before;
        patched(.; $section) // (. + "\n" + ($section.lines | map(select(startswith("+")) | .[1:]) | join("\n"))))
    elif ($edit.content // $edit.contents | type) == "string" then $edit.content // $edit.contents
    else $before | replaced($edit.old_string // $edit.old_str // $edit.find // ""; $edit.new_string // $edit.new_str // $edit.replace // ""; $edit.replace_all // false) end) as $after
  | added($kind; $before; $after)[];
