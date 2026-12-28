# Dotfiles

- This repo is the global config for this machine, not just a project. `.agents/AGENTS.md` is symlinked into Claude (as `~/.claude/CLAUDE.md`), Codex, Antigravity, and Grok. Never add a `CLAUDE.md` or `.claude/CLAUDE.md` to this repo: Claude Code then reads it instead of this file. Put rules that must reach every agent in `.agents/AGENTS.md`; keep this file for facts about the machine and this repo's workflow.
- This repo is public. Personal data, such as anything that names Tyler's
  family, goes in the private `tylerlaprade/dotfiles-private` repo at
  `~/Code/dotfiles-private`, and the code that reads it stays here.
  `install.sh` clones it after the GitHub sign-in. It holds Hex's vocabulary as
  `hex/vocabulary.json`, which `sync-hex.py` merges three ways like the other
  syncs, and the daily sync carries it between the Macs like this repo.
- Two Macs use this repo: Tyler's laptop, whose role is `personal`, and an agent
  host, whose role is `agent`. `scripts/setup/machines.conf` gives each Mac's
  HostName its role, and `machine-role` prints this Mac's. Every Mac gets one
  setup: anything Tyler would want at any Mac he sits at goes in `Brewfile`,
  `LaunchAgents/` and the shared part of `install.sh`. A role's own
  `Brewfile.<role>`, `LaunchAgents/<role>/` and `case` arm in `install.sh` hold
  only what differs between the Macs, and something specific to one Mac's
  hardware or situation may not belong in the setup at all. On a Mac the table
  does not list, `install.sh` and the daily sync stop and print the line to
  add. Removing a line from a Brewfile uninstalls nothing. The CI checks that
  set up a fresh Mac give their runner a line ending in `ci`, which marks it as
  no Mac of Tyler's: every settings sync gives it the repo's settings and
  carries none of its own into the repo (`threeway.takes_only`).
- The daily sync runs `scripts/sync/check-app-settings.py`, which files agent
  ledger feedback once for each installed app or `~/.config` folder whose
  settings no sync carries. Carry it, or record in
  `scripts/setup/app-settings.conf` how it travels or why it stays.
- Most config files in `~/.config/` are symlinked from this repo, but some (like `helix/languages.toml`) are separate copies with a split/merge workflow (e.g. to keep secrets out of the repo). Before editing a config, check with `readlink` whether the live file is a symlink or a copy. If it's a copy, edit the live file at `~/.config/` directly, then sync the change back here.
- The settings files apps write for themselves are copies too: Claude Code's `.claude/settings.json`, Zed's
  `.config/zed/settings.json`, Antigravity's `.gemini/antigravity-cli/settings.json` and Grok's
  `.grok/config.toml`. Each app writes its own copy, and a session edits the repo's, which the
  `com.tylerlaprade.app-settings` launch agent merges into the app's copy within seconds.
  `scripts/sync/sync-app-settings.py` merges the two key by key against the text they last agreed on: a key
  changed on one side takes that side's value, and a key changed on both takes the repo's. It changes each
  setting in the file's own text, so comments and formatting stay. An app value that gives way is printed and
  filed once to the agent ledger with its file, key and both values, so a lead brings it to Tyler. The daily
  sync carries the apps' changes into the repo and commits them, so an app's write never blocks a pull.
- For Claude Code flags, model settings, or hook behavior, check current official
  docs and the installed bundle under `~/.local/share/claude/versions/` before
  editing. Version-specific memory and old presets are not current evidence.
- `docs/claude-code-context-and-cache.md` explains the compaction, idle, and
  cache settings in `.claude/settings.json`, the options left off, and a
  keepalive design that was measured but not built.
- Kid mode blocks pointer input with an event tap in `scripts/kid_trackpad.py`,
  run by a launch agent that follows the root Kanata daemon's TCP port. A launch
  daemon cannot create that tap on macOS 15, and seizing the trackpad's HID
  device has no effect on this Mac. Do not bring back Mouse Keys or “Ignore
  built-in trackpad”: any mouse, including a virtual one, then disables the
  trackpad even while unlocked, so shared defaults keep that setting off.
- Before asking Tyler for an Accessibility or Input Monitoring grant, say which
  entry will appear in Privacy & Security and what it is for. An entry he cannot
  identify reads as malware, and he removes it ("I think it's probably a major
  design smell," 2026-10-05, after removing three). Apple's `/usr/bin/python3`
  holds one on purpose, for `kid_trackpad.py`; if it disappears, ask again with
  that reason. Never ask for `/bin/bash`, and never run a probe that makes macOS
  prompt for a shell or interpreter: a grant to one covers every script it runs.
- On macOS 27, reading another app's data needs that app's switch under the
  reading app in Privacy & Security › Files & Folders, and macOS never asks:
  it lists the app there, switched off, the first time it is refused. The
  browser settings sync reads Brave's and Chrome's Local State, so it runs
  inside `Dotfiles Settings Sync.app` (`scripts/DotfilesSettingsSync.swift`,
  built and signed by `scripts/setup/install-settings-sync.sh`, opened by
  `scripts/sync/browser-settings.sh`, through `run-in-settings-sync-app.sh`),
  which holds those two switches on purpose; install.sh asks Tyler for them
  through needs-you when they are off. The sync's `brew upgrade` runs inside
  the same app (`run-in-settings-sync-app.sh exec`), through heavy, so macOS's
  App Management notice names the app and not Homebrew's Python.
- `sfltool dumpbtm` opens a macOS password dialog on Tyler's screen every time
  it runs, even with its output redirected. On 2026-11-06 he saw them repeat
  during a login item investigation and asked who was spamming them. Read login
  items through System Events with `osascript`, and an app's own
  launch-at-login setting through its CLI or settings. If only `sfltool
  dumpbtm` can answer, ask Tyler first and run it once.
- `kanata-setup` (`scripts/bin/kanata-setup.sh`, also run by `install.sh` on
  every Mac) installs Homebrew's Kanata with the Karabiner driver
  package that Kanata release supports, read from the socket the binary expects
  (v6.2.0 before Kanata 1.13, v8.0.0 after), and removes Karabiner-Elements,
  whose newer driver and keyboard grabs broke Kanata. `~/.local/bin/kanata` is
  signed with the Developer ID as `com.tylerlaprade.kanata`, so its Input
  Monitoring and Accessibility grants survive upgrades.
- Dock autohide stays on. `com.zeitalabs.jottleai` is Monologue and remains
  excluded from synced defaults because it stores account data.
- GPG uses Homebrew's `pinentry-mac` and macOS Keychain for its passphrase.
  Claude startup does not prewarm GPG. Reload changed agent settings with
  `gpgconf --reload gpg-agent`; do not kill the agent during signed work.
- `install.sh` is the one installer, and is safe to run on any Mac at any
  time: it installs what is missing, upgrades every tool to its latest release
  through `scripts/sync/upgrade-tools.sh`, keeps live settings through the
  three-way sync, and runs sudo only for a change that needs it, which asks for
  Touch ID on the Mac's screen. Each step that waits on Tyler, such as a sudo
  that needs him, the GitHub sign-in, a permission switch, Kanata's driver or
  the power settings, goes through `scripts/bin/needs-you.sh`. Run from a tab
  in Workers or Named, or from no terminal, such as an agent's shell, while a
  Rex app is connected, the step gets its own tab in the Rex session "Needs
  you", which closes the moment the step ends, so only the steps reach Tyler.
  Run from a tab he has open anywhere else, or from a terminal outside Rex, it
  asks right there. With neither a terminal nor a Rex app, it asks nothing and
  lists what needs Tyler at the end. When he closes a step's tab to mean "not
  now", the step waits for later: `install.sh` goes on and lists it as a
  skipped next step instead of a failure. A second run
  changes nothing: on each push that changes a file the setup uses, and daily,
  Offline Mac sets up a fresh runner from
  `bootstrap.sh` for each role, runs `install.sh` again and compares
  `scripts/setup/setup-state.sh` snapshots, and Upstream does the same daily
  with the real downloads. The daily sync links config, merges settings and runs the same
  upgrades; it installs nothing new. `install.sh`, the daily sync and
  `setup-state.sh` take turns through `scripts/sync/one-run-at-a-time.sh`,
  since `install.sh` ends by loading the daily sync's job, which runs at
  load, and the two upgrade and link the same tools and write the same
  settings. The daily sync and `setup-state.sh` hold that turn for their
  whole run; `install.sh` takes it only for its steps that do what a sync
  does (upgrades, Homebrew packages, Rust, links, the settings sync), so a
  wait on Tyler, such as a sudo prompt, a sign-in or a permission switch,
  holds up no sync. Power settings need sudo, so `sync-power.py` runs after
  the settings sync's turn, and only from `install.sh`; it reads each role's
  settings from `scripts/setup/power-settings.conf`. Monologue is the
  Homebrew cask.
- Homebrew loads a formula, cask or command from a tap outside its own only
  once it is trusted on that Mac, and trust follows a review: a commit.
  `scripts/sync/trust-brew-taps.sh`, run before the Brewfile step and before
  the daily upgrade, trusts Tyler's own taps whole and, from any other tap,
  each formula and cask the committed Brewfiles name by its full name. Anything
  else installed from another tap stays untrusted, so Homebrew skips it, and
  the agent ledger hears of it once: add it to the Brewfile or uninstall it.
- Third-party installers and updaters run under
  `scripts/setup/keep-shell-files.sh`, which puts back any shell startup file
  they change and fails naming them. When it names one, change how
  `install.sh` calls that installer, as it does for agy.
- The settings sync reads back every change it writes. One that did not land
  is listed, stays pending for retry, and fails the run. The settings watcher
  leaves an identical refused macOS defaults write for the daily run to retry.
  The daily sync keeps one open agent ledger report for each step that fails on
  each Mac, and adds changed words to it as a note.
- A script that files to the agent ledger passes `agent-ledger feedback
  --fit-summary`, because the ledger refuses a summary over 120 characters
  and a script cannot rewrite one: the flag cuts the summary to fit and
  opens the evidence with it whole. A filing that fails leaves a note on
  that Mac, and `agent-ledger list` shows it until the next filing by the
  same reporter succeeds. A CI run files nothing and prints what it would
  have filed.
- Since macOS 26, macOS shows the person at the Mac a dialog for every
  default app change, and duti's old LaunchServices call returns at once
  while nothing changes. So the settings sync never sets a default app on its
  own: it files the changes that wait to the agent ledger once, and they land
  when Tyler, at a moment he chooses, runs `sync-macos-defaults.py
  --confirm-default-apps`, which asks through NSWorkspace and gets his answer
  back. A dismissed dialog is not a decision: the change waits and is offered
  again until it lands or its entry leaves `scripts/setup/default-apps.json`.
  That file lists only the schemes and file types Tyler chose apps for; apps
  claim others for themselves, and neither Mac's export adds them.
- The settings syncs (macOS defaults, login items, default apps, Dock, Night
  Shift, Hex, Codex, browser Local State, Graphite, Helix) carry every setting both
  ways: a change made on either Mac reaches the repo and then the other Mac
  at its next sync, and when both Macs changed the same setting since they
  last agreed, the newer change wins on both. Newer means the change a sync
  saw later. Each sync merges three ways against a base in
  `~/.local/state/dotfiles-sync/` that records this Mac's settings and the
  repo's as its last run left them, so a Mac's own change, which its run is
  the first to see, beats a repo change the other Mac pushed before. A
  setting neither side changed stays as each side has it, so a difference
  already in the base, such as a setting only one Mac has, stays until one
  side changes it. With no base, a Mac takes every value the repo has and
  carries the settings only it has. A change carried either way files
  nothing to the agent ledger. Besides the daily run, the
  `com.tylerlaprade.settings-watch` launch agent runs the daily sync's
  settings part alone (`sync-dotfiles.sh --settings-only`: the pull, the
  settings syncs and the carry) at most once a minute when a carried settings
  file changes, so a change made on a Mac reaches the repo within minutes.
  It watches every carried domain's preferences except Rex's, which changes
  often for nothing, and the ByHost ones, whose file each Mac's hardware UUID
  names. The repo's plist keeps no WatchPaths, so a newly carried domain
  never needs an edit or turns CI red: `scripts/sync/sync-settings-watch.py`,
  run by install.sh before it loads the agents and by the sync right after
  the macOS settings sync, writes each Mac's own copy in
  `~/Library/LaunchAgents` (never a link) with WatchPaths built by
  `scripts/sync/settings_watch.py` from the carried domain files, and loads
  the agent again when that copy changes and its job is idle.
- `scripts/sync/sync-codex-settings.py` carries every setting in
  `~/.codex/config.toml`, ChatGPT's included, through
  `scripts/setup/codex-settings.json`, so a new setting needs no edit here. It
  leaves out only what its rules name: Codex's own records (folder and hook
  trust, prompts already shown), entries that run or read files ChatGPT
  installs, this Mac's audio devices, the legacy `profile` and `profiles` keys
  Codex refuses to write, and secrets. An MCP server's `env` values and headers
  count as secrets, so its key has to be set on each Mac. A plugin ChatGPT
  turned on by itself starts to carry once someone turns it off. The sync
  writes through Codex's own app server (`scripts/sync/codex_app_server.py`),
  which edits the file in place and refuses the write if the file changed
  meanwhile. Open Codex sessions keep their model, effort, service tier and
  personality, and `/tui`'s mode waits for Codex's next start. Each Mac's file
  from before its first synced write stays in
  `~/.local/state/dotfiles-sync/codex-config-before-first-sync.toml`.
- When both Macs' sync commits change one settings file before either has
  the other's, the daily sync's pull settles it per setting with
  `scripts/sync/merge-settings.py`: a setting one side changed takes that
  side, and one both changed takes the side whose commit is later. The daily
  sync dates its commit to when its syncs read the live settings, so that is
  when it first saw each change. A conflict in any other file still undoes
  the merge. Every write to the live machine is logged in
  `~/Library/Logs/dotfiles-sync.log`. `sync-macos-defaults.py --dry-run`
  previews both directions; `--adopt` forces every repo value over the live
  machine, and nothing runs it automatically. `--seed` on the defaults,
  browser and Hex syncs records both sides as they stand and changes
  neither, for a Mac whose settings were kept apart from the repo, so only
  changes made after it carry. VS Code is not installed or synced.
- The daily sync carries this repo and `dotfiles-private` between the Macs.
  Each Mac pulls a repo before applying anything from it: a fast-forward, or a
  merge when the checkout has commits of its own not yet pushed, which is
  undone and reported when it conflicts outside the settings files.
  When a session's uncommitted edit is in a file the pull changes, the pull
  waits instead: `scripts/sync/pull-repo.sh` leaves that work as it is, the
  run goes on with the checkout as it stands, and the agent ledger hears once
  which files it waits on. A running launch agent keeps the code it started
  with, so after its pull the sync starts again each running agent when a repo
  file its program arguments name was written or committed after the agent
  started, and loads again each agent whose committed plist differs from the
  settings launchd holds for it, read from `launchctl print`
  (`scripts/sync/restart-changed-agents.py`, `scripts/sync/launch_agents.py`).
  A job on a schedule is never cut off while it runs. The daily sync's own job
  is loaded again by the settings-only run, since it can't unload itself, and
  an agent Tyler would notice restarting, such as the Rex
  server, Kanata or Hex (the script's NEVER_RESTARTED list), stays on its old
  code: the ledger hears once which, so Bossman can ask him first. Only
  committed code writes the settings both Macs
  take: while a file `scripts/sync/settings-code-edits.sh` names has an
  uncommitted edit, the settings syncs and the push skip that run, and the
  ledger hears once which files. At the end, each Mac commits the files the
  syncs wrote, through `commit-own` so work other sessions staged stays out,
  and pushes. A sync
  writes each repo file through `threeway.write_json`, or calls
  `threeway.record_written` after writing it another way; a file written
  without either never reaches the other Mac. A failed pull, commit or push goes to the agent
  ledger, and a file whose commit failed is tried again on the next run. A run
  that can't reach GitHub, such as one that starts as a Mac wakes, waits up to
  a minute for it, then leaves its pulls and pushes to the next run and files
  nothing. A push that loses to another push (`scripts/sync/push-repo.sh`) is
  no failure: GitHub already has its commits, or the next run merges the newer
  ones first.
  Before that commit, `scripts/sync/private-strings.py` checks the lines it
  would add to this public repo for the strings in `dotfiles-private`'s
  `private-strings.txt` and for Hex vocabulary terms this repo does not
  already use. A file with one stays uncommitted on that Mac, and the ledger
  hears its file and line.
  `install.sh`'s run carries only `dotfiles-private`. A checkout on any branch
  but its default one is not carried.
- `scripts/setup/NEW-MAC.md` is the checklist for setting up another Mac, in
  the order Tyler does it, with each step marked as his or automatic. Keep it
  current when `install.sh`, `carry-keys-and-settings.sh` or `restore.sh` changes.
- `scripts/setup/carry-keys-and-settings.sh` carries a Mac's keys, signing
  identities and settings, and only those, to another Mac:
  `carry-keys-and-settings.sh user@other-mac` copies over Remote Login, and
  with no argument it makes an encrypted archive. `restore.sh` puts either in
  place on the other Mac, and moves a different settings file already there to
  `<name>.pre-restore-<time>`. Neither script asks a question beyond the
  unavoidable passwords: `restore.sh` checks every carried file, signing
  identity and GPG secret key, then removes the copy, or keeps it and says
  why. It ends by proving each carried thing works: `codesign` with each
  identity, `git ls-remote` to GitHub over SSH, a GPG-signed commit that git
  verifies, and the GitHub CLI's sign-in, and exits 1 naming any that fails.
  Projects, `~/Documents`, `~/Desktop`, Claude memories and each Mac's
  own SSH key and `known_hosts` stay where they are; only `~/.ssh/config`
  travels, and `restore.sh` adds GitHub's published host keys for the
  `ssh.github.com:443` route it uses. The signing identities leave the login keychain
  through `security export`, which opens a password dialog for each private
  key, and `restore.sh` imports them and lets `codesign` use them without a
  dialog, so a build run over SSH can sign. It takes only three `/config`
  choices from `~/.claude.json` (`respectGitignore`,
  `claudeInChromeDefaultEnabled`, `externalEditorContext`), and `restore.sh`
  merges them into the new Mac's `~/.claude.json`, keeping its sign-in and IDs.
- Python here runs on Homebrew's `/opt/homebrew/bin/python3`, named in each
  shebang and shell caller, and the checkers target its version. The
  exceptions are `sync-macos-defaults.py`, `sync-browser-local-state.py`,
  `sync-graphite.py`, `apply-macos-defaults.py`, the `threeway.py` they
  import, and `kid_trackpad.py`: they stay on Apple's `/usr/bin/python3` (3.9)
  so macOS Automation, App Data, and Accessibility grants survive Homebrew
  upgrades, and `ruff.toml` checks those files as 3.9. Pyrefly checks them as
  Homebrew's version, because its config cannot give one file its own version.
- The `com.tylerlaprade.recall-mirror` launch agent, in the `agent` role only, runs the recall skill's `scripts/mirror.py` at login and every
  30 minutes: the always-on Mac copies the other Rex hosts' session transcripts into `~/.local/state/recall/hosts/<host>/`
  whenever the host answers, so recall searches an asleep Mac's history too. A host that does not answer is skipped
  until the next run. Any other Mac copies nothing and searches the always-on Mac live.
- Run the Python tests in `tests/` from the repo root as
  `/opt/homebrew/bin/python3 -m unittest tests/<name>.py`; `tests/threeway.py`
  imports the sync module as `scripts.sync.threeway`, which resolves only from
  there. The recall skill's tests run from its root with `PYTHONPATH=scripts`.
  A test that commits in a scratch repository points `GIT_CONFIG_GLOBAL` at `os.devnull` in its `setUp`, as
  `tests/pull_repo.py` does. Otherwise each scratch commit runs Tyler's own hooks and is signed with his key, which
  took that test from 6 seconds to 28.
- `ci-wait [COMMIT]` waits for the runs that check a commit, the ones the
  push run started included, and exits 0 only when each succeeded. It names a
  run that needs a Mac without waiting for it, unless given `--mac`; if that run
  fails, the stuck scan tells the lead whose push it checked. A session
  that pushed here, or to agents, waits on its CI with it, because the push run
  Checks succeeds even when a check in it failed. A commit GitHub never
  ran takes the result of the nearest newer push that contains it, and a run a
  newer push cancelled takes the result of the same workflow's run for such a
  push. `ci-wait` names the commit each result is for. The account's hourly
  GitHub limit is shared by every session and the agent ledger, so `ci-wait`
  asks only for what changed, which GitHub does not count, and waits out a
  spent limit. Use it rather than a loop of your own.
- GitHub gives Tyler's account five Mac jobs at once, shared by every repo, so
  a push asks for a Mac only for what this Mac could not have told it. Each
  push runs Checks, one job on one Linux machine, which runs
  `scripts/ci/linux-checks.sh`: `scripts/ci/quick-checks.sh`, the tests in
  `tests/` that run there (`scripts/ci/run-tests.sh`, which lists the ones that
  need a Mac) and the recall skill's tests. A failed push run would notify Tyler,
  so when a check fails, that run stays green and starts Checks of a commit,
  which fails naming what failed. When the tools did not download, Checks of a
  commit runs the checks itself, on another machine. `scripts/ci/mac-work.py`
  says what the push needs from a Mac. Offline Mac of a commit starts when the push changes a file the
  setup may use, which is every file except the ones
  `scripts/ci/offline-mac/setup_files.py` lists. The check replaces each file
  on the unused list with one that fails the run and names itself, so a file
  the setup starts using turns that run red until it leaves the list. Mac tests
  of a commit starts only for commits without an `Agent-Harness:` line, which
  come from a session without our git hooks, and runs the Mac tests that cover
  them. Daily Mac checks runs the whole Mac set every day.
- A red run of any of these means the pushed code broke, and nothing
  else turns it red. Checks starts them with the workflow's own
  `GITHUB_TOKEN`, so each run's actor is github-actions[bot], GitHub sends
  Tyler no failed-run notice for it, and the stuck scan reports its failure to
  an agent for the commit it checked. One Offline Mac run per branch goes at a
  time, through its workflow's `concurrency` group: the first in line keeps its
  place, even while it waits for a runner, and a newer push replaces only the
  run waiting behind it. The agent Mac's daily sync runs `scripts/ci/daily-mac-result.py`,
  which files to the agent ledger once when the newest Daily Mac checks here, or
  the newest daily Mac run of session-guard or claude-title, failed, got no Mac,
  or has not finished in 36 hours.
- `scripts/ci/offline-mac/check.sh` sets up a fresh
  Mac for each role with no network: `standin.py` stands in for curl, Homebrew,
  every installer and each program they install, answering only the calls the
  setup is known to make, and the check fails on any call it has no answer
  for. When the setup starts making a new call, give `standin.py` the answer
  the real program gives a fresh Mac. Upstream asks the outside-world question
  daily: Daily, a small Ubuntu job, starts it and Daily Mac checks the same way.
  Upstream sets up a fresh Mac for each role from today's real downloads and
  runs the tests that drive third-party programs (`run-tests.sh
  --third-party`), and `scripts/ci/upstream-report.py` reports each thing that
  no longer sets up once, as a failed run whose error names it and quotes
  what failed. Its evidence says whose it is: a failed download, checksum or
  app, or a network or runner failure, is upstream; anything else, such as a
  step of ours failing, a brew error about no download or a second run that
  changed the setup, is reported as possibly our own code, since a real setup
  finds bugs the stand-ins cannot. The stuck scan relays that error to
  Bossman. Rerun runner failures reruns a run whose only
  failures were a runner GitHub never gave or lost, or a step named "Get …",
  which only fetches: up to 8 attempts when every failed job only lacked a
  runner, and 3 otherwise. The failed run starts it from its own last job,
  named `rerun`, because GitHub starts no workflow from an event that
  `GITHUB_TOKEN` caused except a dispatch, so `on: workflow_run` never fires
  for a run the bot started. Give any new workflow the bot starts that job. A
  run that still has no runner after its last attempt reaches the stuck scan as
  a run that checked nothing, not as broken code.
  Never give a workflow `on: push` or `schedule` for jobs that need a Mac
  runner: a failed run notifies the user who triggered it.
- Each push of this repo, and of agents through its own `.config/git/agents.gitconfig`,
  first runs, through `heavy` and three at a time, the tests that cover what
  it changes (`scripts/push-tests.py`, the pre-push hook in
  `.config/git/dotfiles.gitconfig`), in the pushed commit's snapshot, and
  refuses the push when one fails, printing the test's output. Before the
  tests, a push of this repo runs `scripts/ci/quick-checks.sh` on a copy of the
  pushed commit, whatever it changes: lint, the generated hooks and the
  property lists, in about four seconds. A test covers a
  script that it or a helper it uses from `tests/lib` names by path, basename or command name, and a data file only where
  it joins the file's path to its repository root (`REPOSITORY /` or
  `parents[1] /` in Python, `$repo_root/` or `${0:A:h:h}/` in zsh), so a test
  that reads a real data file names it that way, and the daily sync's pushes of
  settings data run nothing. A test that copies a folder whole, or derives what
  it checks from another file, joins a glob to its root instead, such as
  `REPOSITORY.glob("scripts/sync/*.py")` or `RUN_BEFORE_PUSHING = REPOSITORY /
  "scripts/**/*.sh"`, and covers every script the glob matches. A push of code
  can take minutes while its tests wait their turn in heavy, so give the push
  command a timeout of 10 minutes.
  In session-guard, claude-title and cw, a push that changes more than Markdown
  runs that repository's own `./check` in its working tree instead, inside
  heavy: about a minute and a half in session-guard and half a minute in
  claude-title. Every push there first checks the links in its Markdown files.
  In agents a push that changes any code besides tests runs every test (about
  45 seconds under `heavy`), since its libraries and tools reach one another
  through imports and path loads a name search can't follow exactly.
  In each of these repositories, a push that changes a workflow file GitHub
  could not parse is refused.
  A push whose remote branch has commits it lacks is refused before any test
  runs, with a note to pull first.
  A test that passed in a snapshot is not run again for the same content, which
  is the test and every file that would select it, so a push lost after its
  tests passed goes out at once when it is tried again. Pushes that need the
  same test at the same time share one run. The results are in
  `~/.local/state/push-tests`.
  memory-watch pauses these checks only when memory is strained, never for
  processor overload. A test that fails after such a pause runs once more, and
  the push says so.
- `run-on-host <host> <command>` runs a command on another Mac and prints its
  output, without opening a tab there. Use it instead of `rex -S <host> run`
  when only the output matters.
- The Claude status line (`.claude/statusline.sh`) is done only after someone
  has looked at its live render in Rex, captured with `rex-screenshot <block>`
  from a real pane, in light and dark, at the size Tyler sees.
  A mockup, a font preview or a passing test doesn't count: Rex draws ▓ ▒ ░ as
  solid tints, which other fonts hide. On Nov 19 two status line changes
  shipped with flaws the worker's own output showed, and Tyler found them:
  "please don't ever let the status line session be sloppy without checking
  its work again."
- `resume` queues each delayed launch as its own LaunchAgent through
  `scripts/resume_schedule.py`, run by the signed `Resume Scheduler.app`
  (`scripts/ResumeScheduler.swift`) so the Automation grant for Ghostty names
  that app, not Homebrew Python. The scheduling lives here, never in
  session-guard, which `resume` calls only for `last-session`: on 2026-11-06
  Tyler corrected a design that added it there ("Session Guard is a public open
  source project"). A scheduled launch is fixed only after the real command ran
  and its session opened, as in `resume 1s grok -n "what model are you"`: the
  scheduler's tests passed while the first live Grok job failed.
- A tab that `spawn-session` opens in the Rex session Workers closes itself once
  its session has ended. `rex-tab --spawned` tags the tab's shell with the
  session's id and the line it types. `.zshrc` sources `scripts/spawned-tab.zsh`
  only in a tagged shell, and that script asks agents' `bossman/bin/tab-may-close`
  when the line returns 0, or at the first prompt after a Rex restart cut the
  line off. The tab stays open when the line failed, when anyone typed anything
  else in the shell, or when no record shows that a lead ended the session or
  that session-guard gave it up. `~/.local/state/agents/spawned-tabs/<block>`
  says which. `rex-tab` without `--spawned` opens a tab that never closes itself.
- A worker installs, removes or downloads a tool on the Mac, or adds a project
  dependency, only with its lead's approval. A newer version, major ones
  included, of a tool already installed or a dependency the project already
  lists needs none, as long as it comes from the same registry or Homebrew tap
  and not from a git address, a local path or a fork. Neither does an npm
  package installed globally or asked of npx, added in a folder with no
  package.json above it. A worker is a session that
  `spawned-sessions.jsonl` (or a deputy's spawn file) records a lead or another
  session starting, unless its own name is a lead's, or a Codex, Grok or
  `claude -p` session that a lead or worker started. heavy-guard sources
  `.claude/hooks/command-rules.sh` for any command that names a package manager
  or download tool, and `manifest-guard.sh` checks edits of a Cargo.toml,
  package.json, Package.swift, Brewfile or the approval file. Claude Code runs it
  only for those paths, through each hook entry's `if`. The worker's own lead,
  a lead above it, or Tyler grants one thing for an hour with `approve-install
  <session> <what>...`, which appends to
  `~/.local/state/agents/install-approvals.jsonl`. Any other verified lead may
  grant only a named project dependency, which its `scope` field records. Queenspawn's pre-push hook
  reads the same file. command-rules.sh also denies every session `git commit
  --no-verify` or `-n`, `git push --no-verify`, a `core.hooksPath`,
  `user.name` or `user.email` override, a `diff.external` change, killing
  gpg-agent, quitting Google Chrome, `sfltool dumpbtm`, which puts an
  admin-password dialog in front of Tyler, and `gh run list --commit` with a
  short SHA, which lists nothing and exits 0. It lets only a
  Bossman's own session, not its subagents, change a GitHub ruleset or branch
  protection with `gh api` or `curl`. It denies a worker turning sound
  on on the agent Mac. It denies a worker or subagent any `gh run watch`, naming `ci-wait <commit>`, and a lead a backgrounded `gh run watch`, a
  loop over `gh run list` or `view`, and any Monitor of a run, since the stuck scan
  reports push failures and the worker that pushed watches its own CI, and it
  denies any session a Monitor that streams with `tail -f` or `grep
  --line-buffered`, since each line wakes the session.
- Code that Sonnet or Haiku wrote is committed only after an Opus or Fable
  session or subagent has reviewed it with `approve-code <path>...`, in every
  repository. The reviewer reads the change the command prints, runs the code the
  way it will be used, with long and awkward input, then runs the approval line
  at its end. The hook can prove the approval, not the trial. The commit-msg hook (`scripts/comment-check.sh`)
  finds such a commit by its `Co-Authored-By` line, looks the approval up in
  the reviewer's own transcript, and adds an `Agent-Review` line naming the
  model and session. Prose and media need no review, and an edit after the
  review needs a new one. A worker can start the reviewer itself, as an Opus
  subagent. A Codex or Grok session cannot approve.
- Codex reads `~/.codex/hooks.json` as user hooks and any `.codex/hooks.json` in
  a trusted project as project hooks, and runs a command found in both twice
  (Codex hooks docs). Global hooks live in `.agents/hooks/global.json`. Each
  hook names its event and its Claude and Codex commands. A hook for only
  one needs a reason. Run `scripts/sync/global_hooks.py --write` to update
  the hooks in `.claude/settings.json` and `.codex/hooks/global.json`.
  `sync-dotfiles.sh` checks both files and links the Codex output to
  `~/.codex/hooks.json`. Never move the Codex output to
  this repo's `.codex/hooks.json`. Keep one format per layer: hooks in both
  `hooks.json` and `config.toml` load together with a startup warning.
- Never set Ghostty's `window-theme = dark`. With separate light and dark
  terminal themes it recolored the terminal itself, not just the tab bar, and
  Tyler had it removed (2026-11-05).
- Rex's Done sound is on in the Air's Rex app and off in the Pro's, because
  Tyler sits at the Air and the Pro sits closed in a room where someone may
  sleep. It is the `done.playsSound` field of `Workspace.programActivityStatusPreferences`
  in each Mac's `com.superlogical.rex` defaults, a JSON blob the defaults sync
  does not carry, so set it per Mac. The Air's Rex app also shows the Pro's
  tabs, so the one Done sound plays for a Pro lead there. Error stays quiet,
  and Blocked plays for question dialogs and the "Needs you" session. The
  `com.tylerlaprade.rex-mute-workers` LaunchAgent runs
  `scripts/rex-mute-workers.lua`, which mutes a tab outside Bosses and
  "Needs you" once in each connected app, when a program in it first reports a
  status, so workers stay quiet. It never mutes a tab that only runs a command:
  Rex shows Tyler a pop-up for each mute that fails, and such a tab has often
  closed by then. Rex keeps a mute when an app reconnects or relaunches. Claude Code and
  Codex turn off their own local terminal bells. Its log is
  `~/Library/Logs/rex-mute-workers.log`.
