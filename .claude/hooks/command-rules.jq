# Reads shfmt's JSON syntax tree of a shell command and prints one line per finding, tab-separated:
#   install <how> <item>      a tool installed on or removed from the Mac
#   dependency <how> <item>   a project dependency added by a package manager
#   run <runner> <item>       a package a runner fetches unless it is already installed
#   manifest <path>           a shell write to a Brewfile
#   approval <how>            a call of approve-install, or how a command only names it or its grants: lookup, search
#   rule <name>               a command every session is denied: one of Tyler's command rules, or one that misleads
#                             or interrupts him
#   checkout <folder> <name>  a git checkout of one name, which discards edits when it names files, not a branch
#   sound                     AppleScript that turns sound output on
#   shell <base64 code>       code a shell runs from a string, which the caller parses in turn
# $raw is the command's text, for the Brewfile entries a shell write adds.

include "dependencies";

def base: sub(".*/"; "");

def unescaped: gsub("\\\\(?<c>.)"; "\(.c)");

def quoted_unescaped: gsub("\\\\(?<c>[$`\"\\\\])"; "\(.c)");

def text_of:
  [.Parts[]? |
    if .Type == "Lit" then .Value | unescaped
    elif .Type == "SglQuoted" then .Value
    elif .Type == "DblQuoted" then
      [.Parts[]? |
        if .Type == "Lit" then .Value | quoted_unescaped
        elif .Type == "ParamExp" then "$" + (.Param.Value // "")
        else "$(...)" end] | join("")
    elif .Type == "ParamExp" then "$" + (.Param.Value // "")
    else "$(...)" end] | join("");

def words: [.Args[]? | text_of];

def after_options: until(length == 0 or (.[0] | startswith("-") | not); .[1:]);

def unwrapped:
  if length == 0 then .
  else (.[0] | base) as $name
  | if $name | IN("sudo", "doas", "command", "builtin", "exec", "nohup", "time", "caffeinate", "heavy", "noglob", "xargs") then .[1:] | after_options | unwrapped
    elif $name == "nice" then .[1:] | (if .[0] == "-n" then .[2:] else after_options end) | unwrapped
    elif $name == "env" then .[1:] | until(length == 0 or ((.[0] | startswith("-") or test("^[A-Za-z_][A-Za-z0-9_]*=")) | not); .[1:]) | unwrapped
    elif $name == "codex-job" then .[2:] | unwrapped
    elif $name | IN("timeout", "gtimeout") then .[1:] | after_options | .[1:] | unwrapped
    else . end
  end;

def calls: .. | objects | select(.Type? == "CallExpr") | words | unwrapped | select(length > 0);

def operands($valued):
  reduce .[] as $word ({skip: false, out: []};
    if .skip then .skip = false
    elif $word == "--" or $word == "-" then .
    elif $word | startswith("-") then .skip = ($word | IN($valued[]))
    else .out += [$word] end)
  | .out;

def option_values($names):
  . as $words
  | [range(length) | select($words[.] | IN($names[])) | $words[. + 1] // empty]
    + [$words[] | capture("^(?<name>--?[^=]+)=(?<value>.*)$")? | select(.name | IN($names[])) | .value];

def after($word): (index($word) // length) as $at | .[$at + 1:];

def global_flag: any(.[]; IN("-g", "--global", "--location=global", "-g=true", "--global=true")) or (indices(["--location", "global"]) | length > 0);

def finding($kind; $how; $item): [$kind, $how, $item];

def names_option($names): any(.[]; . as $word | $names | any(. as $name | $word == $name or ($word | startswith($name + "="))));

def npm_registry: any(.[]; test("^--([^=]*:)?registry(=|$)"));

def source_note($other): if $other then " from another source" else "" end;

def runner($how; $valued; $package_options; $rest):
  option_values($package_options) as $packages
  | (if ($packages | length) > 0 then $packages[] else ($rest | operands($valued))[0] // empty end)
  | finding("run"; $how; .);

def uv_injections($how): option_values(["--with", "--with-editable", "--with-requirements"])[] | finding("dependency"; $how + " --with"; .);

def venv_path: contains("/") and (test("^(/usr/|/opt/homebrew/|/Library/|/System/)") | not);

def pip_valued: ["-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-t", "--target", "--prefix", "--root", "-i", "--index-url", "--extra-index-url", "-f", "--find-links", "--platform", "--python-version", "--implementation", "--abi", "--upgrade-strategy", "--src", "--progress-bar", "--log", "--cache-dir", "--cert", "--client-cert", "--trusted-host", "--proxy", "--timeout", "--retries", "--exists-action", "--python", "-C", "--config-settings", "--report", "--root-user-action", "--only-binary", "--no-binary", "--global-option"];

def pip($arguments; $executable; $activated):
  ($arguments | operands(pip_valued)) as $operands
  | ($activated or ($executable | venv_path)) as $in_venv
  | ($arguments | names_option(["-i", "--index-url", "--extra-index-url", "-f", "--find-links"]) | source_note(.)) as $source
  | if ($operands[0] // "") == "install" then
      ($operands[1:][], ($arguments | option_values(["-r", "--requirement"]))[])
      | if $in_venv then finding("dependency"; "pip install\($source)"; .) else finding("install"; "pip install"; .) end
    elif ($operands[0] // "") == "uninstall" and ($in_venv | not) then $operands[1:][] | finding("install"; "pip uninstall"; .)
    else empty end;

def package_findings($activated):
  (.[0] | base) as $name | .[1:] as $arguments |
  if $name == "brew" then
    ($arguments | operands([])) as $operands | ($operands[0] // "") as $subcommand
    | if $subcommand | IN("install", "reinstall", "uninstall", "remove", "rm", "untap") then $operands[1:][] | finding("install"; "brew \($subcommand)"; .)
      elif $subcommand == "tap" then $operands[1:2][] | finding("install"; "brew tap"; .)
      elif $subcommand == "autoremove" then finding("install"; "brew autoremove"; "autoremove")
      elif $operands[0:2] == ["bundle", "cleanup"] and ($arguments | any(IN("--force", "-f"))) then finding("install"; "brew bundle cleanup --force"; "bundle cleanup")
      else empty end
  elif $name == "npm" then
    ($arguments | operands(["--registry", "--prefix", "--location", "--tag", "--cache", "--userconfig", "-w", "--workspace", "--omit", "--include", "--install-strategy", "-p", "--package", "-c", "--call"])) as $operands
    | ($operands[0] // "") as $subcommand
    | ($arguments | global_flag) as $global
    | ($arguments | npm_registry | source_note(.)) as $source
    | if $subcommand | IN("install", "i", "in", "ins", "inst", "insta", "instal", "isnt", "isnta", "isntal", "isntall", "add") then
        $operands[1:][] | if $global then finding("install"; "npm install -g\($source)"; .) else finding("dependency"; "npm install\($source)"; .) end
      elif $global and ($subcommand | IN("uninstall", "un", "unlink", "remove", "rm", "r")) then $operands[1:][] | finding("install"; "npm uninstall -g"; .)
      elif $subcommand | IN("exec", "x") then $arguments | runner("npm exec"; ["-p", "--package", "-c", "--call", "-w", "--workspace"]; ["-p", "--package"]; $arguments | after($subcommand))
      else empty end
  elif $name == "npx" then $arguments | runner("npx"; ["-p", "--package", "-c", "--call", "--cache", "--registry", "--prefix", "-w", "--workspace"]; ["-p", "--package"]; $arguments)
  elif $name == "pnpm" then
    ($arguments | operands(["--filter", "-F", "-C", "--dir", "--registry", "--store-dir", "--package"])) as $operands
    | ($operands[0] // "") as $subcommand
    | ($arguments | global_flag) as $global
    | ($arguments | npm_registry | source_note(.)) as $source
    | if $subcommand | IN("add", "install", "i") then
        $operands[1:][] | if $global then finding("install"; "pnpm add -g\($source)"; .) else finding("dependency"; "pnpm add\($source)"; .) end
      elif $global and ($subcommand | IN("remove", "rm", "uninstall", "un")) then $operands[1:][] | finding("install"; "pnpm remove -g"; .)
      elif $subcommand == "dlx" then $arguments | runner("pnpm dlx"; ["--package", "-c"]; ["--package"]; $arguments | after("dlx"))
      else empty end
  elif $name == "bun" then
    ($arguments | operands(["--cwd", "-c", "--config", "--registry", "-p", "--package"])) as $operands
    | ($operands[0] // "") as $subcommand
    | ($arguments | global_flag) as $global
    | ($arguments | npm_registry | source_note(.)) as $source
    | if $subcommand | IN("add", "a", "install", "i") then
        $operands[1:][] | if $global then finding("install"; "bun add -g\($source)"; .) else finding("dependency"; "bun add\($source)"; .) end
      elif $global and ($subcommand | IN("remove", "rm")) then $operands[1:][] | finding("install"; "bun remove -g"; .)
      elif $subcommand == "x" then $arguments | runner("bun x"; ["-p", "--package"]; ["-p", "--package"]; $arguments | after("x"))
      else empty end
  elif $name == "bunx" then $arguments | runner("bunx"; ["-p", "--package"]; ["-p", "--package"]; $arguments)
  elif $name == "yarn" then
    ($arguments | operands(["--cwd"])) as $operands
    | ($arguments | npm_registry | source_note(.)) as $source
    | if $operands[0:2] == ["global", "add"] then $operands[2:][] | finding("install"; "yarn global add\($source)"; .)
      elif $operands[0:2] == ["global", "remove"] then $operands[2:][] | finding("install"; "yarn global remove"; .)
      elif ($operands[0] // "") == "add" then $operands[1:][] | finding("dependency"; "yarn add\($source)"; .)
      elif ($operands[0] // "") == "dlx" then $arguments | runner("yarn dlx"; ["-p", "--package"]; ["-p", "--package"]; $arguments | after("dlx"))
      else empty end
  elif $name == "cargo" then
    [$arguments[] | select(startswith("+") | not)] as $cargo
    | ($cargo | operands(["-Z", "--config", "--color", "-C"]))[0] as $subcommand
    | ($cargo | after($subcommand)) as $rest
    | ["--version", "--vers", "--git", "--branch", "--tag", "--rev", "--path", "--root", "--index", "--registry", "--features", "-F", "--profile", "--target", "--target-dir", "-j", "--jobs", "--bin", "--example", "--config", "-Z", "--color", "--message-format", "--rename", "-p", "--package", "--manifest-path", "--targets", "--pkg-url", "--pkg-fmt", "--bin-dir", "--install-path", "--strategies", "--disable-strategies"] as $valued
    | ($rest | option_values(["--git"])) as $git
    | ($rest | names_option(["--index", "--registry", "--pkg-url"]) | source_note(.)) as $source
    | if $subcommand | IN("install", "binstall") then
        if $rest | any(IN("--list", "--path", "-h", "--help") or startswith("--path=")) then empty
        elif ($git | length) > 0 then $git[] | finding("install"; "cargo \($subcommand)"; .)
        else ($rest | operands($valued))[] | finding("install"; "cargo \($subcommand)\($source)"; .) end
      elif $subcommand == "uninstall" then ($rest | operands($valued))[] | finding("install"; "cargo uninstall"; .)
      elif $subcommand == "add" then
        if $rest | any(IN("--path", "-h", "--help") or startswith("--path=")) then empty
        elif ($git | length) > 0 then $git[] | finding("dependency"; "cargo add"; .)
        else ($rest | operands($valued))[] | finding("dependency"; "cargo add\($source)"; .) end
      else empty end
  elif $name | test("^pip[0-9.]*$") then pip($arguments; .[0]; $activated)
  elif ($name | test("^python[0-9.]*$")) and $arguments[0:2] == ["-m", "pip"] then pip($arguments[2:]; .[0]; $activated)
  elif $name == "uv" then
    ($arguments | operands(["--directory", "--project", "-p", "--python", "--with", "--from", "--index", "--default-index", "--config-file", "--cache-dir", "--group", "--optional", "--extra", "--package"])) as $operands
    | ($arguments | names_option(["--index", "--default-index", "--index-url", "--extra-index-url", "-i", "-f", "--find-links"]) | source_note(.)) as $source
    | if $operands[0:2] == ["tool", "install"] then (($arguments | option_values(["--with", "--from", "--with-editable", "--with-requirements"]))[], $operands[2:][]) | finding("install"; "uv tool install\($source)"; .)
      elif $operands[0:2] == ["tool", "uninstall"] then $operands[2:][] | finding("install"; "uv tool uninstall"; .)
      elif $operands[0:2] == ["tool", "run"] then ($arguments | uv_injections("uv tool run")), ($arguments | runner("uv tool run"; ["--from", "--with", "--with-editable", "--with-requirements", "-p", "--python", "--index"]; ["--from"]; $arguments | after("run")))
      elif $operands[0] == "run" then $arguments | uv_injections("uv run")
      elif ($operands[0] // "") == "add" then $operands[1:][] | finding("dependency"; "uv add\($source)"; .)
      elif $operands[0:2] == ["pip", "install"] then
        $operands[2:][] | if $arguments | any(IN("--system", "--break-system-packages")) then finding("install"; "uv pip install --system"; .) else finding("dependency"; "uv pip install\($source)"; .) end
      else empty end
  elif $name == "uvx" then ($arguments | uv_injections("uvx")), ($arguments | runner("uvx"; ["--from", "--with", "--with-editable", "--with-requirements", "-p", "--python", "--index"]; ["--from"]; $arguments))
  elif $name == "pipx" then
    ($arguments | operands(["--python", "--spec", "--index-url", "--pip-args", "--suffix"])) as $operands
    | ($operands[0] // "") as $subcommand
    | ($arguments | names_option(["--index-url", "--pip-args", "--spec"]) | source_note(.)) as $source
    | if $subcommand == "install" then $operands[1:][] | finding("install"; "pipx install\($source)"; .)
      elif $subcommand == "uninstall" then $operands[1:][] | finding("install"; "pipx uninstall"; .)
      elif $subcommand == "uninstall-all" then finding("install"; "pipx uninstall-all"; "uninstall-all")
      elif $subcommand == "inject" then $operands[2:][] | finding("install"; "pipx inject"; .)
      elif $subcommand == "run" then $arguments | runner("pipx run"; ["--spec", "--python", "--index-url", "--pip-args"]; ["--spec"]; $arguments | after("run"))
      else empty end
  elif $name == "gem" then
    ($arguments | operands(["-v", "--version", "-i", "--install-dir", "-n", "--bindir", "--source", "-s", "-P", "--trust-policy", "--platform"])) as $operands
    | ($arguments | names_option(["--source", "-s", "--clear-sources"]) | source_note(.)) as $source
    | if ($operands[0] // "") | IN("install", "i") then $operands[1:][] | finding("install"; "gem \($operands[0])\($source)"; .)
      elif ($operands[0] // "") == "uninstall" then $operands[1:][] | finding("install"; "gem uninstall"; .)
      else empty end
  elif $name == "go" then
    ($arguments | operands(["-C", "-o", "-p", "-tags", "-ldflags", "-gcflags", "-asmflags", "-buildmode", "-compiler", "-gccgoflags", "-installsuffix", "-mod", "-modfile", "-overlay", "-pgo", "-pkgdir", "-toolexec"])) as $operands
    | if ($operands[0] // "") == "install" then $operands[1:][] | select(startswith(".") or startswith("/") | not) | finding("install"; "go install"; .) else empty end
  elif $name == "mas" then
    ($arguments | operands([])) as $operands
    | if ($operands[0] // "") | IN("install", "purchase", "lucky", "get", "uninstall") then $operands[1:][] | finding("install"; "mas \($operands[0])"; .) else empty end
  elif $name == "swift" and ($arguments | operands([]))[0:2] == ["package", "add-dependency"] then ($arguments | operands([]))[2:3][] | finding("dependency"; "swift package add-dependency"; .)
  elif $name == "installer" then ($arguments | option_values(["-pkg", "-package"]))[] | finding("install"; "installer"; base)
  elif $name | IN("cp", "ditto", "rsync", "mv", "gcp", "gmv") then
    ($arguments | operands(["-t", "--target-directory", "-S", "--suffix", "-e", "--rsh", "--exclude", "--include", "--filter", "-f"])) as $operands
    | if ($operands | length) >= 2 and ($operands[-1] | test("^(~|\\$HOME|/Users/[^/]+)?/Applications(/|$)")) then $operands[:-1][] | finding("install"; "\($name) into Applications"; base)
      elif $name | IN("mv", "gmv") then $operands[:-1][] | select(test("^(~|\\$HOME|/Users/[^/]+)?/Applications/[^/]+")) | finding("install"; "mv out of Applications"; base)
      else empty end
  elif $name | IN("rm", "trash", "srm", "rmtrash") then
    ($arguments | operands([]))[] | select(test("^(~|\\$HOME|/Users/[^/]+)?/Applications/[^/]+")) | finding("install"; "\($name) from Applications"; base)
  else empty end;

def shells: "^(sh|bash|zsh|dash|ksh|fish)$";

def interpreters: "^(python[0-9.]*|node|ruby|perl|php|bun|deno|osascript|pwsh)$";

def fetch: (.[0] | base) | IN("curl", "wget");

def fetched_urls:
  [.[1:][] | select(test("^[a-z]+://"))] as $urls
  | if ($urls | length) > 0 then $urls[] else (.[1:] | operands(["-o", "--output", "-H", "--header", "-d", "--data", "-X", "--request", "-u", "--user", "-A", "--user-agent", "-e", "--referer", "-b", "--cookie", "-c", "--cookie-jar", "-w", "--write-out", "-x", "--proxy", "-T", "--upload-file", "-F", "--form", "-K", "--config", "-O", "--output-document", "-P", "--directory-prefix", "--output-dir", "-m", "--max-time", "--connect-timeout", "-r", "--range", "-E", "--cert", "--cacert", "--key"]))[] end;

def saves:
  (.[0] | base) as $name | .[1:] as $arguments
  | if $name == "curl" then $arguments | any(test("^-[A-Za-z]*[oO]") or IN("--output", "--remote-name", "--remote-name-all", "--output-dir") or startswith("--output="))
    else
      ($arguments | any(test("^-[A-Za-z]*O-$") or IN("--output-document=-", "--spider"))) as $to_stdout
      | ([range($arguments | length) as $at | select(($arguments[$at] | test("^-[A-Za-z]*O$") or . == "--output-document") and $arguments[$at + 1] == "-")] | length > 0) as $to_dash
      | ($to_stdout or $to_dash) | not
    end;

def executable_mode: test("^[ugoa]*[+=][rwxXst]*x") or (test("^[0-7]{3,4}$") and ((.[-3:-2] | tonumber) % 2 == 1));

def makes_executable: (.[0] | base) == "chmod" and (.[1:] | any(executable_mode));

def reads_code_from_stdin:
  (.[0] // "" | base) as $name | .[1:] as $arguments
  | (($arguments | index("--")) // ($arguments | length)) as $end
  | if $name | test(shells) then
      ($arguments | any(test("^-[A-Za-z]*c[A-Za-z]*$")) | not)
      and (($arguments | any(test("^-[A-Za-z]*s[A-Za-z]*$"))) or ($arguments[:$end] | operands([]) | length == 0))
    elif $name | test(interpreters) then
      ($arguments | any(IN("-c", "-e", "-m", "-E", "--eval", "-p", "--print", "-r")) | not)
      and ($arguments[:$end] | operands([]) | length == 0)
    else false end;

def stages: if .Cmd?.Type? == "BinaryCmd" and (.Cmd.Op | IN("|", "|&")) then (.Cmd.X | stages), (.Cmd.Y | stages) else . end;

def first_words: [.. | objects | select(.Type? == "CallExpr") | words | unwrapped][0] // [];

def code_arguments:
  words as $words
  | (($words | length) - ($words | unwrapped | length)) as $skipped
  | .Args[$skipped:] as $arguments
  | $words[$skipped:] as $unwrapped
  | ($unwrapped[0] // "" | base) as $name
  | [range(1; $unwrapped | length) | select($unwrapped[.] | startswith("-") | not)][0] as $first_operand
  | if $name | IN("eval", "source", ".") then $arguments[1:][]
    elif $name | test(shells) then
      ([range(1; $unwrapped | length) | select($unwrapped[.] | test("^-[A-Za-z]*c[A-Za-z]*$"))][0]) as $flag
      | if $flag != null then $arguments[$flag + 1] // empty elif $first_operand != null then $arguments[$first_operand] else empty end
    elif $name | test(interpreters) then
      ([range(1; $unwrapped | length) | select($unwrapped[.] | IN("-c", "-e", "-E", "--eval"))][0]) as $flag
      | if $flag != null then $arguments[$flag + 1] // empty elif $first_operand != null then $arguments[$first_operand] else empty end
    else empty end;

def interpreter_approvals:
  .. | objects | select(.Type? == "CallExpr")
  | select(words | unwrapped | (.[0] // "" | base | test(interpreters)))
  | code_arguments | text_of
  | select(test("(^|[^A-Za-z0-9_.-])approve-install([^A-Za-z0-9_.-]|$)")
      and test("\\b(run|Popen|call|check_call|check_output|system|exec[a-zA-Z_]*|spawn[a-zA-Z_]*)\\s*\\("))
  | finding("approval"; ""; "");

def fetched_code:
  [calls] as $all
  | if $all | any(fetch) | not then empty
    else
      (.. | objects | select(.Type? == "BinaryCmd" and (.Op | IN("|", "|&"))) | [(.X | stages), (.Y | stages)] as $stages
        | range(1; $stages | length) as $at
        | ($stages[$at] | first_words) as $reader
        | select($reader | reads_code_from_stdin)
        | $stages[:$at][] | calls | select(fetch) | fetched_urls | finding("install"; "a download piped into \($reader[0] | base)"; .)),
      (.. | objects | select(.Type? == "CallExpr") | code_arguments | .. | objects | select(.Type? | IN("CmdSubst", "ProcSubst")) | calls | select(fetch) | fetched_urls | finding("install"; "a download run as code"; .)),
      (if $all | any(makes_executable) then $all[] | select(fetch and saves) | fetched_urls | finding("install"; "a download made executable"; .) else empty end)
    end;

def nested_code:
  (.. | objects | select(.Type? == "CallExpr") | words | unwrapped | select(length > 0) | . as $words | ($words[0] | base) as $name
    | if $name | test(shells) then ([range(1; length) | select($words[.] | test("^-[A-Za-z]*c[A-Za-z]*$"))][0]) as $flag | select($flag != null) | $words[$flag + 1] // empty
      elif $name == "eval" then $words[1:] | join(" ")
      elif $name == "ssh" then
        (reduce $words[1:][] as $word ({skip: false, host: false, out: []};
          if .host then .out += [$word]
          elif .skip then .skip = false
          elif $word | IN("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w") then .skip = true
          elif $word | startswith("-") then .
          else .host = true end) | .out | join(" "))
      else empty end),
  (.. | objects | select(.Cmd?.Type? == "CallExpr") | select(.Cmd | words | unwrapped | (.[0] // "" | base | test(shells)) and reads_code_from_stdin) | .Redirs[]? | select(.Op | IN("<<", "<<-", "<<<")) | (.Hdoc // .Word) | text_of),
  (.. | objects | select(.Type? == "BinaryCmd" and (.Op | IN("|", "|&"))) | [(.X | stages), (.Y | stages)] as $stages
    | range(1; $stages | length) as $at
    | select($stages[$at] | first_words | (.[0] // "" | base | test(shells)) and reads_code_from_stdin)
    | $stages[:$at][] | calls | select(fetch | not) | .[1:] | join(" "));

def manifest_name: base | test("^Brewfile(\\.[A-Za-z0-9_-]+)?$");

def manifest_writes:
  (.. | objects | select(.Redirs?) | .Redirs[] | select(.Op | IN(">", ">>", ">|", "&>", "&>>", "<>")) | .Word | text_of | select(manifest_name)),
  (calls | (.[0] | base) as $name | .[1:] as $arguments
    | if $name == "tee" then $arguments | operands([])[] | select(manifest_name)
      elif $name | IN("sed", "gsed", "perl") then if $arguments | any(test("^-[A-Za-z0-9]*i") or startswith("--in-place")) then $arguments[] | select(manifest_name) else empty end
      elif $name | IN("cp", "mv", "ln", "install", "rsync", "ditto", "gcp", "gmv") then
        ($arguments | operands(["-t", "--target-directory", "-m", "--mode", "-o", "-g", "-S", "--suffix"])) as $operands
        | if ($operands | length) >= 2 and (($operands[-1] | manifest_name) or ((($operands[-1] | endswith("/")) or $operands[-1] == ".") and ($operands[:-1] | any(manifest_name)))) then $operands[-1] else empty end
      elif $name == "brew" and ($arguments | operands([]))[0:2] == ["bundle", "dump"] then ($arguments | option_values(["--file"]))[0] // "Brewfile"
      else empty end);

def git_parts:
  reduce .[] as $word ({skip: false, global: [], subcommand: null, rest: []};
    if .subcommand != null then .rest += [$word]
    elif .skip then .skip = false | .global += [$word]
    elif $word | IN("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix") then .skip = true | .global += [$word]
    elif $word | startswith("-") then .global += [$word]
    else .subcommand = $word end);

def skips_hooks:
  reduce .[] as $word ({skip: false, done: false, found: false};
    if .done or .found then .
    elif .skip then .skip = false
    elif $word == "--" then .done = true
    elif $word | IN("-m", "-F", "-C", "-c", "-t", "--message", "--file", "--reuse-message", "--reedit-message", "--template", "--author", "--date", "--cleanup", "--fixup", "--squash", "--trailer", "--pathspec-from-file") then .skip = true
    elif $word | test("^--no-veri(f|fy)?$") then .found = true
    elif ($word | test("^-[A-Za-z]+$")) and ($word[1:] | test("^[^mFCctuS]*n")) then .found = true
    else . end)
  | .found;

def writes_diff_external:
  (map(ascii_downcase)) as $lower
  | ($lower | index("diff.external")) != null
    and (($lower | any(IN("--unset", "--unset-all", "--add", "--replace-all", "--rename-section", "--remove-section", "set", "unset", "rename-section", "remove-section")))
      or (operands(["-f", "--file", "--blob", "--type", "--default", "--comment", "--value"]) | map(ascii_downcase) | (index("diff.external") as $at | $at != null and length > $at + 1)));

def chrome_name: gsub("\\\\"; "") | ascii_downcase | . == "chrome" or . == "google chrome" or (startswith("google chrome") and (startswith("google chrome for testing") | not));

def before_separator: (index("--") // length) as $end | .[:$end];

def after_separator: (index("--")) as $at | if $at == null then [] else .[$at + 1:] end;

def starts_a_branch: any(IN("--orphan", "--track", "-t") or startswith("--orphan=") or startswith("--track=") or test("^-[A-Za-z]*[bB]"));

def checkout_operands: operands(["--conflict", "--pathspec-from-file"]);

def discards_work($git):
  $git.rest as $rest
  | ($rest | before_separator) as $options
  | if $git.subcommand == "stash" then ($rest[0] // "") | IN("list", "show") | not
    elif $git.subcommand == "reset" then $options | any(IN("--hard", "--merge"))
    elif $git.subcommand == "checkout" then
      (($rest | after_separator | length) > 0) or (($options | starts_a_branch | not) and ($options | checkout_operands | length) > 1) or ($options | any(. == "." or IN("-f", "--force") or test("^-[A-Za-z]*f[A-Za-z]*$")))
    elif $git.subcommand == "switch" then $options | any(IN("-f", "--force", "--discard-changes"))
    elif $git.subcommand == "restore" then ($options | any(IN("--staged", "-S"))) and ($options | any(IN("--worktree", "-W")) | not) | not
    elif $git.subcommand == "clean" then $options | any(IN("--dry-run") or test("^-[A-Za-z]*n[A-Za-z]*$")) | not
    else false end;

def reverses_a_diff:
  (.. | objects | select(.Type? == "BinaryCmd" and (.Op | IN("|", "|&"))) | [(.X | stages), (.Y | stages)] as $stages
    | range(1; $stages | length) as $at
    | select([$stages[:$at][] | first_words | select((.[0] // "" | base) == "git") | .[1:] | git_parts | select(.subcommand == "diff")] | length > 0)
    | $stages[$at] | first_words | select((.[0] // "" | base) == "git") | .[1:] | git_parts
    | select(.subcommand == "apply" and (.rest | before_separator | any(. == "--check") | not) and (.rest | before_separator | any(. == "--reverse" or test("^-[A-Za-z]*R[A-Za-z]*$")))));

def approval_calls:
  .. | objects | select(.Type? == "CallExpr") | words
  | select(unwrapped | (.[0] // "" | base) == "approve-install")
  | finding("approval"; if .[0] == "command" and (.[1] | test("^-p?[vV]$")) then "lookup" else "" end; "");

def names_grants: contains("install-approvals");

def grant_mentions: [.. | strings | select(names_grants)] | length;

def is_the_pattern($name):
  .[:index($name)]
  | all(.[]; test("^-|^[0-9]+$") and (test("^-[A-Za-z]*e.|^--regexp=") | not))
    and (.[-1] // "" | IN("-g", "--glob", "--iglob", "--include") | not);

def searches_for_grants:
  grant_mentions as $mentions
  | words | unwrapped | (.[0] // "" | base) as $name
  | if $name == "git" then .[1:] | git_parts | select(.subcommand == "grep") | .rest
    elif $name | IN("rg", "grep", "egrep", "fgrep", "ag", "ack", "fd") then .[1:]
    else empty end
  | [.[] | select(names_grants)] as $named
  | ($named | length) == 1 and $mentions == 1
    and ($named[0] | contains("/") | not)
    and ($named[0] | startswith("-") | not)
    and (($named[0] | test("[.*?{\\[]") | not) or is_the_pattern($named[0]))
    and (any(.[]; . == "-f" or . == "--file" or startswith("--file=")) | not);

def grant_searches:
  grant_mentions as $all
  | select($all > 0 and $all == ([.. | objects | select(.Type? == "CallExpr") | select(any(searches_for_grants; .)) | grant_mentions] | add))
  | finding("approval"; "search"; "");

def git_rules:
  calls | select((.[0] | base) == "git") | .[1:] | git_parts as $git
  | ([range($git.global | length) as $at | select($git.global[$at] | IN("-c", "--config-env")) | $git.global[$at + 1] // empty]
      + [$git.global[] | capture("^--config-env=(?<value>.*)$")?.value]) as $settings
  | (if $settings | any(test("^user\\.(name|email)"; "i")) then finding("rule"; "identity"; "") else empty end),
    (if $settings | any(test("^diff\\.external"; "i")) then finding("rule"; "diff-external"; "") else empty end),
    (if ($git.subcommand | IN("commit", "push")) and ($settings | any(test("^core\\.hookspath"; "i"))) then finding("rule"; "no-verify"; "") else empty end),
    (if $git.subcommand == "commit" and ($git.rest | skips_hooks) then finding("rule"; "no-verify"; "") else empty end),
    (if $git.subcommand == "push" and ($git.rest | (index("--") // length) as $end | .[:$end] | any(test("^--no-veri(f|fy)?$"))) then finding("rule"; "no-verify"; "") else empty end),
    (if $git.subcommand == "config" and ($git.rest | writes_diff_external) then finding("rule"; "diff-external"; "") else empty end),
    (if discards_work($git) then finding("rule"; "discard"; "") else empty end);

def fed_checkouts:
  .. | objects | select(.Type? == "CallExpr") | words | select((.[0] // "" | base) == "xargs") | unwrapped
  | select((.[0] // "" | base) == "git") | .[1:] | git_parts
  | select(.subcommand == "checkout" and (.rest | starts_a_branch | not))
  | finding("rule"; "discard"; "");

def within($folder): if startswith("/") or startswith("~") or startswith("$") or $folder == "" then . else $folder + "/" + . end;

def inside($scope): .[:($scope | length)] == $scope;

def located_calls:
  . as $tree
  | [paths(objects | select(.Type? | IN("Subshell", "CmdSubst", "ProcSubst"))),
      (paths(objects | select(.Type? == "BinaryCmd" and (.Op? | IN("|", "|&")))) | (. + ["X"]), (. + ["Y"]))] as $scopes
  | [paths(objects | select(.Type? == "CallExpr")) as $path | $tree | getpath($path)
      | words as $words
      | ($words | unwrapped) as $unwrapped
      | {path: $path, at: .Pos.Offset, words: $unwrapped,
          variables: ([.Assigns[]?.Name.Value] + [$words[:($words | length) - ($unwrapped | length)][] | capture("^(?<name>[A-Za-z_][A-Za-z0-9_]*)=")?.name])}
      | select(.words | length > 0)] as $calls
  | $calls[] as $call
  | {call: $call.words,
      variables: $call.variables,
      folder: ([$calls[] | select(.at < $call.at and (.words[0] | base | IN("cd", "pushd")))
          | select(.path as $cd | all($scopes[] | select(. as $scope | $cd | inside($scope)); . as $scope | $call.path | inside($scope)))]
        | sort_by(.at)
        | reduce .[].words as $cd (""; . as $folder | $cd[1:] | operands([]) | .[0] // "~" | within($folder)))};

def git_folder($git; $folder): reduce ($git.global | option_values(["-C"])[]) as $into ($folder; . as $so_far | $into | within($so_far));

def named_checkouts:
  located_calls
  | .folder as $folder | .call as $call
  | select($call[0] | base == "git")
  | ($call[1:] | git_parts) as $git
  | ($git.rest | checkout_operands) as $operands
  | select($git.subcommand == "checkout" and ($operands | length) == 1 and ($git.rest | (index("--") == null) and (starts_a_branch | not)))
  | finding("checkout"; git_folder($git; $folder); $operands[0]);

def plain_commits:
  any(.. | objects | select(.Type? == "DeclClause") | .Args[]?; .Name?.Value? == "GIT_INDEX_FILE") as $exports_index
  | located_calls
  | .folder as $folder | .call as $call
  | select(($call[0] | base == "git") and ($exports_index or any(.variables[]; . == "GIT_INDEX_FILE") | not))
  | ($call[1:] | git_parts) as $git
  | ($git.global + ($git.rest | before_separator)) as $options
  | select($git.subcommand == "commit" and ($options | any(IN("--amend", "--dry-run", "--help", "-h")) | not))
  | ($options | any(. == "--allow-empty")) as $empty
  | select(($empty and ($options | any(IN("--only", "-o")))) | not)
  | finding("commit"; git_folder($git; $folder); if $empty then "empty" else "plain" end);

def located_package_findings($activated): located_calls | .folder as $folder | .call | package_findings($activated) | . + [$folder];

def reverse_diff_rules: reverses_a_diff | finding("rule"; "reverse-diff"; "");

def process_rules:
  (calls | (.[0] | base) as $name | .[1:] as $arguments
    | if $name == "gpgconf" and ($arguments | any(. == "--kill" or startswith("--kill="))) and ($arguments | any(IN("gpg-agent", "all", "--kill=gpg-agent", "--kill=all"))) then finding("rule"; "gpg-agent"; "")
      elif ($name | IN("killall", "pkill")) and ($arguments | any(contains("gpg-agent"))) then finding("rule"; "gpg-agent"; "")
      elif $name == "gpg-connect-agent" and ($arguments | any(test("killagent"; "i"))) then finding("rule"; "gpg-agent"; "")
      elif ($name | IN("killall", "pkill")) and ($arguments | operands(["-F", "-G", "-g", "-P", "-s", "-t", "-U", "-u", "-j", "-c"]) | any(chrome_name)) then finding("rule"; "chrome"; "")
      else empty end),
  (.. | objects | select(.Type? == "CallExpr") | select(words | unwrapped | (.[0] // "" | base) == "kill")
    | [.. | objects | select(.Type? | IN("Lit", "SglQuoted")) | .Value] as $literals
    | (if $literals | any(contains("gpg-agent")) then finding("rule"; "gpg-agent"; "") else empty end),
      (if $literals | any(chrome_name) then finding("rule"; "chrome"; "") else empty end));

def trap_rules:
  calls | (.[0] | base) as $name | .[1:] as $arguments
  | if $name == "sfltool" and ($arguments | any(. == "dumpbtm")) then finding("rule"; "sfltool"; "")
    elif $name == "gh" and ($arguments[0:2] | IN(["run", "list"], ["run", "ls"])) and ($arguments | option_values(["--commit", "-c"]) | any(test("^[0-9a-fA-F]{4,39}$"))) then finding("rule"; "short-sha"; "")
    elif $name == "codex" and ($arguments | operands(["-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env"]))[0] == "queue" and ($arguments | any(IN("-h", "--help")) | not) then finding("rule"; "codex-queue"; "")
    elif ($name == "codex-send" and ($arguments[0] // "-" | startswith("-") | not)) or ($name == "on-host" and $arguments[1] == "codex-send" and ($arguments[2] // "-" | startswith("-") | not)) then finding("rule"; "codex-send"; "")
    else empty end;

def review_rules:
  calls | select((.[0] | base) == "rex") | .[1:] | operands(["-S", "--server", "-C", "--client", "--timeout", "--color", "--to", "--before", "--after", "--index", "-s", "--session", "-c", "--cwd", "--window", "--shell", "--env"]) as $operands
  | if ($operands[0:2] == ["window", "move"] and (option_values(["--to"]) | any(. == "Review"))) or $operands[0:2] == ["new", "Review"] or $operands[0:3] == ["session", "new", "Review"] or (($operands[0:2] == ["window", "new"] or $operands[0] == "run" or ($operands[0:2] == ["api", "call"] and any($operands[]; . == "session.new_block"))) and (.[:index("--") // length] | option_values(["-s", "--session"]) | any(. == "Review"))) then finding("rule"; "review-tab"; "")
    else empty end;

def parsed_options($valued_shorts; $valued_longs):
  reduce .[] as $word ({pending: null, options: [], operands: []};
    if .pending != null then .options += [{name: .pending, value: $word}] | .pending = null
    elif $word | test("^--[^=]+=") then .options += [$word | capture("^(?<name>--[^=]+)=(?<value>[\\s\\S]*)$")]
    elif $word | IN($valued_longs[]) then .pending = $word
    elif $word | startswith("--") then .options += [{name: $word, value: ""}]
    elif $word | test("^-.") then
      ($word | capture("^-(?<flags>[^\($valued_shorts)]*)(?<valued>[\($valued_shorts)]?)(?<value>[\\s\\S]*)$")) as $short
      | .options += [$short.flags | split("")[] | {name: "-\(.)", value: ""}]
      | if $short.valued == "" then .
        elif $short.value == "" then .pending = "-" + $short.valued
        else .options += [{name: "-" + $short.valued, value: ($short.value | ltrimstr("="))}] end
    else .operands += [$word] end);

def sends($method_names; $body_names):
  ([.options[] | select(.name | IN($method_names[])) | .value | ascii_upcase] | last) as $method
  | if $method != null then $method | IN("GET", "HEAD") | not
    else any(.options[]; .name | IN($body_names[])) end;

def gh_api_request:
  select((.[0] | base | IN("gh", "gh-background")) and .[1] == "api")
  | .[2:] | parsed_options("XfFHqtp"; ["--method", "--field", "--raw-field", "--header", "--jq", "--template", "--preview", "--cache", "--hostname", "--input"])
  | {addresses: .operands, writes: sends(["-X", "--method"]; ["-f", "-F", "--field", "--raw-field", "--input"])};

def curl_request:
  select((.[0] | base) == "curl")
  | .[1:] | parsed_options("AbCcDdEeFHKmoPQrTtUuwXxYyz"; ["--request", "--url", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode", "--json", "--form", "--form-string", "--upload-file", "--header", "--user", "--output", "--write-out", "--config"])
  | {addresses: (.operands + [.options[] | select(.name == "--url") | .value]),
      writes: (sends(["-X", "--request"]; ["-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode", "--json", "-F", "--form", "--form-string", "-T", "--upload-file"])
        and (any(.options[]; .name | IN("-X", "--request")) or (any(.options[]; .name | IN("-G", "--get")) | not)))};

def xargs_calls:
  .. | objects | select(.Type? == "CallExpr") | words | select((.[0] // "" | base) == "xargs")
  | .[([range(length) as $at | select(.[$at] | base | IN("gh", "gh-background", "curl")) | $at][0] // length):]
  | select(length > 0);

def assigned_values: [(.. | objects | .Value? | objects | select(.Parts?) | text_of), (.. | objects | select(.Type? == "ForClause") | .Loop.Items[]? | text_of)];

def names_merge_rule: test("(^|/)(rulesets|branches/[^?]+/protection)([/?]|$)");

def ruleset_rules:
  assigned_values as $assigned
  | def reaches(matches): matches or (contains("$") and any($assigned[]; matches));
  ((calls, xargs_calls) | (gh_api_request, (curl_request | select(any(.addresses[]; reaches(contains("api.github.com")))))))
  | select((.writes and any(.addresses[]; reaches(names_merge_rule)))
      or (any(.addresses[]; reaches(test("(^|/)graphql/?$"))) and ($raw | test("\\b(create|update|delete)(RepositoryRuleset|BranchProtectionRule)\\s*\\("))))
  | finding("rule"; "ruleset"; "");

def ci_polls:
  (.[0] | base) as $name | .[1:] as $arguments
  | select($name == "gh")
  | ($arguments | operands(["-R", "--repo"])) as $operands
  | $operands[0:2] as $subcommand
  | select($subcommand | IN(["run", "watch"], ["run", "list"], ["run", "ls"], ["run", "view"], ["pr", "checks"]))
  | $subcommand;

def stream_rules:
  calls | (.[0] | base) as $name | .[1:] as $arguments
  | if $name == "tail" and ($arguments | any(test("^-[A-Za-z0-9]*[fF]") or startswith("--follow"))) then finding("rule"; "stream"; "")
    elif ($name | IN("grep", "egrep", "fgrep", "rg")) and ($arguments | any(. == "--line-buffered")) then finding("rule"; "stream"; "")
    else empty end;

def ci_rules:
  (calls | ci_polls | select(. == ["run", "watch"]) | finding("rule"; "ci-run-watch"; "")),
  (calls | ci_polls | finding("rule"; "ci-call"; "")),
  (calls | ci_polls | select(. == ["run", "watch"]) | finding("rule"; "ci-watch"; "")),
  (calls | select((.[0] | base) == "gh" and (.[1:] | any(. == "--watch"))) | finding("rule"; "ci-watch"; "")),
  (.. | objects | select(.Type? | IN("WhileClause", "ForClause")) | calls | ci_polls | finding("rule"; "ci-watch"; ""));

def applescripts:
  .. | objects | select(.Cmd?.Type? == "CallExpr") | . as $statement
  | ($statement.Cmd | words | unwrapped) as $words
  | select(($words[0] // "" | base) == "osascript")
  | ([range(1; $words | length) | select($words[.] == "-e") | $words[. + 1] // empty]
      + [$statement.Redirs[]? | select(.Op | IN("<<", "<<-", "<<<")) | (.Hdoc // .Word) | text_of])
  | join("\n") | gsub("\\\\(?=[\"'])"; "") | ascii_downcase;

def applescript_rules:
  "(\"google chrome\"|id \"com\\.google\\.chrome\")" as $chrome
  | applescripts
  | (if test("quit\\s+app(lication)?\\s+\($chrome)") or test("tell\\s+app(lication)?\\s+\($chrome)(\\s+to)?\\s+quit\\b") or test("application\\(\\s*[\"'](google chrome|com\\.google\\.chrome)[\"']\\s*\\)\\.quit\\(") then finding("rule"; "chrome"; "") else empty end),
    (if test("without\\s+output\\s+muted") or test("output\\s+muted\\s*(:|\\s)\\s*(false|no|0)\\b") or test("outputmuted\\s*:\\s*false") or test("outputvolume\\s*:") or test("set\\s+volume\\s+(output\\s+volume\\s+)?[0-9]") or test("setvolume\\(\\s*[0-9]") then finding("sound"; ""; "") else empty end);

([calls | select((.[0] | base) == "source" or .[0] == ".") | .[1] // "" | select(endswith("/activate"))] | length > 0) as $activated
| [
    located_package_findings($activated),
    fetched_code,
    (manifest_writes as $path | [$raw | scan("(?:^|[^A-Za-z0-9_])(?:brew|cask|tap|mas|vscode|whalebrew)\\s+\\\\?[\"']([^\"'\\\\]+)")[0]] as $entries | if ($entries | length) > 0 then $entries[] | finding("manifest"; $path; .) else finding("manifest"; $path; "Brewfile") end),
    approval_calls,
    grant_searches,
    interpreter_approvals,
    git_rules,
    fed_checkouts,
    named_checkouts,
    plain_commits,
    reverse_diff_rules,
    process_rules,
    trap_rules,
    ci_rules,
    stream_rules,
    review_rules,
    ruleset_rules,
    applescript_rules,
    (nested_code | select(length > 0) | finding("shell"; ""; @base64))
  ]
| unique[]
| @tsv
