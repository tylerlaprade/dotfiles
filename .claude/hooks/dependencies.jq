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
  else index($old) as $at
    | if $at == null then error("the text to replace is not in the file")
      elif $all then split($old) | join($new)
      else .[:$at] + $new + .[$at + ($old | length):] end end;

def patch_sections:
  "^\\s*\\*\\*\\* (?<operation>Add|Update|Delete) File: (?<path>.*?)\\s*$" as $opening
  | "^\\s*\\*\\*\\* Move to: (?<target>.*?)\\s*$" as $moving
  | reduce split("\n")[] as $line ([];
      if $line | test($opening) then
        . + [$line | capture($opening) | .target = .path | .lines = []]
      elif length == 0 then .
      elif $line | test($moving) then .[-1].target = ($line | capture($moving).target)
      elif $line | test("^\\*\\*\\* (Begin Patch|End Patch|End of File)") then .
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

def patch_text: .command // .patchText;

def named_text($names): [.[$names[]] | strings][0] // error("the edit has a shape this check does not know");

def edited_path: named_text(["file_path", "path", "Path", "target_file"]);

def edited_manifests:
  (.tool_input // .toolInput // {}) as $edit
  | if ($edit | patch_text | type) == "string" then
      $edit | patch_text | patch_sections[] | [.path, .path], (select(.target != .path) | [.target, .path])
    else $edit | edited_path | [., .] end
  | . as [$path, $source]
  | select($path | manifest_kind != null)
  | [$path, ($path | manifest_kind), $source] | @tsv;

def after_edit($path; $original):
  if (patch_text | type) == "string" then . as $edit
    | reduce ($edit | patch_text | patch_sections[] | select(.path == $path or .target == $path)) as $section ($original;
        if $section.target != $path then ""
        else patched(.; $section) // error("the patch does not match the file") end)
  elif (.content // .contents // .Content | type) == "string" then .content // .contents // .Content
  else reduce ((.edits // .Edits // [.])[]) as $step ($original;
    replaced($step | named_text(["old_string", "old_str", "oldString", "find", "Target"]);
      $step | named_text(["new_string", "new_str", "newString", "replace", "Replacement"]);
      $step.replace_all // $step.replaceAll // false)) end;

def added_by_edit($path; $before; $kind; $source; $original):
  (.tool_input // .toolInput // {} | after_edit($path; $original)) as $after
  | (if $source != $path and ($source | manifest_kind) == $kind then $original | dependencies($kind) // [] else [] end) as $moved
  | (added($kind; $before; $after) - $moved)[];
