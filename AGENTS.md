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
- New app defaults domains stay local until reviewed. The monthly lead
  runs `review-settings` in Rex on either Mac. It syncs the private
  adapter's monthly apps through the existing Rex permissions and prints
  which keys changed. The background sync skips these apps. Each Mac logs
  per-app outcomes in `monthly-status.json` and `private-status.json` under
  `~/.local/state/dotfiles-sync/`. The review then lists untracked preferences,
  disagreements and writes waiting a week for an app to close. Run
  `review-settings --reviewed` after the review. It records names and
  statuses locally. Differences and overdue writes stay on the list
  until resolved. An unreachable Mac makes the command fail.
- The private settings sync uses `scripts/sync/private_settings.py` to
  select typed preferences from mixed files and defaults domains. It uses
  the same merge and undo records as the other settings. Only validated
  choices enter `dotfiles-private/settings/`. When both Macs start with
  different choices, each keeps its own until the choices agree. The sync
  waits to change JSON files while the app is open.
- Most config files in `~/.config/` are symlinked from this repo, but some (like `helix/languages.toml`) are separate copies with a split/merge workflow (e.g. to keep secrets out of the repo). Before editing a config, check with `readlink` whether the live file is a symlink or a copy. If it's a copy, edit the live file at `~/.config/` directly, then sync the change back here.
- The settings files apps write for themselves are copies too: Claude Code's `.claude/settings.json`, Zed's
  `.config/zed/settings.json`, Antigravity's `.gemini/antigravity-cli/settings.json` and Grok's
  `.grok/config.toml`. Each app writes its own copy, and a session edits the repo's, which the
  `com.tylerlaprade.app-settings` launch agent merges into the app's copy within seconds.
  `scripts/sync/sync-app-settings.py` merges the two key by key against the text they last agreed on: a key
  changed on one side takes that side's value, and a key changed on both takes the repo's. It changes each
  setting in the file's own text, so comments and formatting stay. A conflict goes to the ledger once
  without either value. ChatGPT shortcuts merge by command. The daily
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
- Use `install.sh` to bring a new or existing Mac up to date. It's the one
  installer. It's safe to run again at any time. It installs what's missing,
  upgrades every tool to the latest release through `scripts/sync/upgrade-tools.sh`,
  and keeps live settings through the three-way sync. The daily sync links config,
  merges settings and runs the same upgrades. The daily sync installs nothing new.
- Running setup twice with the same inputs must leave the Mac as it was after the
  first run. Offline Mac checks this daily and on pushes that change a file setup
  uses. For each role it sets up a fresh runner from `bootstrap.sh`, runs
  `install.sh` again and compares `scripts/setup/setup-state.sh` snapshots. Upstream
  repeats this daily with real downloads.
- Only the steps that need Tyler should interrupt him. Setup uses sudo only for a
  change that needs it. Touch ID appears on the Mac's screen. Route each step that
  needs him through `scripts/bin/needs-you.sh`, including GitHub sign-in,
  permissions, Kanata's driver, power settings and sudo when it needs him.
  - With Rex connected, a step started from Workers, Named or no terminal gets a tab
    in “Needs you” until the step ends. In another open tab or a terminal outside
    Rex, ask there. With neither terminal nor Rex app, ask nothing and list the
    steps at the end.
  - Closing the step's tab means “not now.” Continue setup and list the skipped step
    at the end. A skipped step is not a failure.
- Keep setup and sync from changing the same files at once without making sync wait
  for Tyler. The daily sync starts as soon as setup loads its job at the end. The
  daily sync and `setup-state.sh` each hold their turn through
  `scripts/sync/one-run-at-a-time.sh` for the whole run. Setup takes a turn only for
  upgrades, Homebrew packages, Rust, links and settings sync. Only setup runs
  `sync-power.py`, after releasing the settings turn because power changes need
  sudo. It reads each role's settings from `scripts/setup/power-settings.conf`.
- Monologue is the Homebrew cask.
- Homebrew loads a formula, cask or command from a tap outside its own only
  once it is trusted on that Mac, and trust follows a review: a commit.
  `scripts/sync/trust-brew-taps.sh`, run before the Brewfile step and before
  the daily upgrade, trusts Tyler's own taps whole and, from any other tap,
  each formula and cask the committed Brewfiles name by its full name. Anything
  else installed from another tap stays untrusted, so Homebrew skips it, and
  the agent ledger hears of it once: add it to the Brewfile or uninstall it.
- The nightly Homebrew upgrade (`scripts/sync/upgrade-homebrew-packages.sh`)
  also upgrades apps that update themselves, but only while they are closed and
  owned by this account. An open app is left to its own updater, because
  replacing ChatGPT while it ran made it quit. Zoom isn't covered: its package
  needs an admin password.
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
- A removal travels only after the Mac and repo agreed on the value,
  both stores were readable and at least half the previous keys remain.
  A changed list replaces the old list. Git keeps the repo copies.
  Before writing a live setting, the sync saves the previous state
  and the expected result in `~/.local/state/dotfiles-sync/undo/`. Those
  private records can contain entire files. Never share them. Run
  `undo-settings` on the affected Mac to list them newest first, then
  `undo-settings ID` to restore one. Undo refuses to overwrite a later
  edit and saves the inverse before writing. A listed attempt may have
  failed or been refused by the app. Changes to a running app can wait
  until its next start.
- The settings syncs (macOS defaults, login items, default apps, Dock, Night
  Shift, Hex, Codex, browser Local State, Graphite, Helix) carry settings both
  ways: a change made on either Mac reaches the repo and then the other Mac
  at its next sync, and when both Macs changed the same setting since they
  last agreed, the newer change wins on both. Newer means the change a sync
  saw later. Each sync merges three ways against a base in
  `~/.local/state/dotfiles-sync/` that records this Mac's settings and the
  repo's as its last run left them, so a Mac's own change, which its run is
  the first to see, beats a repo change the other Mac pushed before. A
  setting neither side changed stays as each side has it, so a difference
  already in the base, such as a setting only one Mac has, stays until one
  side changes it. With no base, a Mac takes compatible repo values and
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
- The Air's nightly history backup reaches the Pro over SSH by its `.local`
  name, or, when that doesn't answer, through a Unix socket that `rex forward`
  carries over Rex's Tailscale connection. SSH checks the Pro's saved host key
  on both. When neither answers, the settings-watch agent tries once more that
  day: at its first run at least three hours later, and its 8 PM start makes
  sure there is one.
- New Codex settings should travel between Macs without anyone maintaining a list of
  settings to copy. `scripts/sync/sync-codex-settings.py` carries
  `~/.codex/config.toml` settings, including ChatGPT's, through
  `scripts/setup/codex-settings.json` by default.
  - The sync excludes only Codex's own records of folder trust, hook trust and
    prompts already shown, entries that run or read files ChatGPT installs, local
    audio devices, the legacy `profile` and `profiles` keys Codex refuses to write,
    and secrets. MCP server `env` values and headers count as secrets. Set the key
    on each Mac.
  - A plugin ChatGPT enabled by itself starts to travel once someone turns it off.
- To avoid overwriting a concurrent edit, the sync writes in place through Codex's
  app server (`scripts/sync/codex_app_server.py`), which refuses the write if the
  file has changed. Each Mac keeps its pre-sync file at
  `~/.local/state/dotfiles-sync/codex-config-before-first-sync.toml`.
- A synced setting can take effect later. Open Codex sessions keep their model,
  effort, service tier and personality. The `/tui` mode changes at the next start.
- When both Macs' sync commits change one settings file before either has
  the other's, the daily sync's pull settles it per setting with
  `scripts/sync/merge-settings.py`: a setting one side changed takes that
  side, and one both changed takes the side whose commit is later. The daily
  sync dates its commit to when its syncs read the live settings, so that is
  when it first saw each change. A conflict in any other file still undoes
  the merge. Every write to the live machine is logged in
  `~/Library/Logs/dotfiles-sync.log`. `sync-macos-defaults.py --dry-run`
  previews both directions. `--adopt` tries compatible repo values,
  and nothing runs it automatically. `--seed` on the defaults,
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
- Tyler shouldn't have to decide whether it's safe to remove the transfer copy.
  `carry-keys-and-settings.sh` and `restore.sh` ask only for unavoidable passwords.
  `restore.sh` checks every carried file, signing identity and GPG secret key before
  removing the copy. If `restore.sh` keeps the copy, it says why.
- Only keys, signing identities and settings travel. Run
  `scripts/setup/carry-keys-and-settings.sh user@other-mac` for Remote Login or omit
  the argument for an encrypted archive. On the receiving Mac, `restore.sh` accepts
  either and saves a differing settings file as `<name>.pre-restore-<time>`.
  - Projects, `~/Documents`, `~/Desktop` and Claude memories stay put. From
    `~/.claude.json` only `respectGitignore` and
    `externalEditorContext` travel. Restore merges those two `/config` choices and
    keeps the receiving Mac's sign-in and IDs.
  - Of the SSH files only `~/.ssh/config` travels. Each Mac keeps its own key and
    `known_hosts`. Restore adds GitHub's published host keys for its
    `ssh.github.com:443` route.
- A build over SSH needs to sign without a dialog. `security export` asks for a
  password for each private key leaving the login keychain. Restore imports the
  identities and lets `codesign` use them without a dialog.
- Restore finishes by trying `codesign` with each identity, `git ls-remote` to
  GitHub over SSH, a GPG-signed commit verified by git and the GitHub CLI's sign-in.
  It exits 1 and names any failure.
- Python here runs on Homebrew's `/opt/homebrew/bin/python3`, named in each
  shebang and shell caller, and the checkers target its version. The
  exceptions are `sync-macos-defaults.py`, `sync-browser-local-state.py`,
  `sync-graphite.py`, `apply-macos-defaults.py`, the `threeway.py` they
  import, and `kid_trackpad.py`: they stay on Apple's `/usr/bin/python3` (3.9)
  so macOS Automation, App Data, and Accessibility grants survive Homebrew
  upgrades, and `ruff.toml` checks those files as 3.9. Pyrefly checks them as
  Homebrew's version, because its config cannot give one file its own version.
- The `com.tylerlaprade.recall-mirror` launch agent, in the `agent` role only, runs `scripts/recall_mirror.py` at login and every
  30 minutes: the always-on Mac copies the other Rex hosts' session transcripts into `~/.local/state/recall/hosts/<host>/`
  whenever the host answers, so recall searches an asleep Mac's history too. A host that does not answer is skipped
  until the next run. Any other Mac copies nothing and searches the always-on Mac live.
- Run the Python tests in `tests/` from the repo root as
  `/opt/homebrew/bin/python3 -m unittest tests/<name>.py`; `tests/threeway.py`
  imports the sync module as `scripts.sync.threeway`, which resolves only from
  there. Recall and its tests live in [its own repo](https://github.com/tylerlaprade/recall). Its settings are in `.config/recall/config.toml`.
  A test that commits in a scratch repository points `GIT_CONFIG_GLOBAL` at `os.devnull` in its `setUp`, as
  `tests/pull_repo.py` does. Otherwise each scratch commit runs Tyler's own hooks and is signed with his key, which
  took that test from 6 seconds to 28.
- A session that pushes to dotfiles or agents follows the result of its push. Run
  `ci-wait [COMMIT]`. The Checks workflow can succeed even when a check it starts
  fails. `ci-wait` follows those runs too.
- Exit 0 means the runs `ci-wait` waited for succeeded. By default it names Mac runs
  without waiting for them. Use `--mac` to wait for those too. If a Mac run fails,
  the stuck scan tells the lead responsible for the push.
- Check which commit each result covers. If GitHub skipped a commit, `ci-wait` uses
  the nearest newer push containing it. If a newer push canceled a run, it uses the
  same workflow on such a push. It names the commit for each result.
- Every session and the ledger share the account's hourly GitHub limit. Use
  `ci-wait` instead of a polling loop. It checks for changes without spending the
  limit on unchanged results and waits when the limit runs out.
- GitHub gives Tyler's account five Mac jobs at once, shared by every repo, so
  a push asks for a Mac only for what this Mac could not have told it. Each
  push runs Checks, one job on one Linux machine, which runs
  `scripts/ci/linux-checks.sh`: `scripts/ci/quick-checks.sh` and the tests in
  `tests/` that run there (`scripts/ci/run-tests.sh`, which lists the ones that
  need a Mac). A failed push run would notify Tyler,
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
- Catch unintended changes before they reach GitHub. In dotfiles and agents,
  `scripts/push-tests.py` tests the pushed commit's snapshot under `heavy`, three
  tests at a time. A failure stops the push and prints the test output. The hooks
  are in `.config/git/dotfiles.gitconfig` and `.config/git/agents.gitconfig`. Give a
  code push ten minutes because tests may wait their turn.
- Write tests so a change to what they read selects them.
  - Name scripts by path, basename or command in the test or its helper in
    `tests/lib`.
  - Join a real data file's path to the repo root. In Python use `REPOSITORY /` or
    `parents[1] /`. In zsh use `$repo_root/` or `${0:A:h:h}/`.
  - For a whole directory or inputs derived from another file, join a glob to the
    root. Examples include `REPOSITORY.glob("scripts/sync/*.py")` and
    `RUN_BEFORE_PUSHING = REPOSITORY / "scripts/**/*.sh"`. Every matching script
    selects the test.
- Daily settings-data pushes select no tests. Every dotfiles push still runs
  `scripts/ci/quick-checks.sh` before tests on a copy of the pushed commit. It
  checks lint, generated hooks and property lists in about four seconds.
- In agents, imports and path loads can hide dependencies from a name search. A push
  changing code outside tests runs every test, about 45 seconds under `heavy`.
- In session-guard, claude-title and cw every push checks Markdown links first.
  Changes beyond Markdown also run the repo's `./check` under `heavy` in its working
  tree. Allow about a minute and a half in session-guard and half a minute in
  claude-title.
- In all these repos a workflow change GitHub can't parse stops the push. If the
  remote branch has commits the push lacks, the hook refuses it before testing and
  says to pull first.
- Pushes share one run of the same test. A snapshot pass in
  `~/.local/state/push-tests` counts again when the test and every input that
  selects it are unchanged, including on a retried push.
- Only memory strain makes memory-watch pause these checks. Processor overload
  doesn't. A test that fails after a pause runs once more and the push reports the
  retry.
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
- Keep Tyler's delayed launches in dotfiles. Session Guard is a public open source
  project. `resume` calls it only for `last-session`.
- Give Ghostty's Automation grant a recognizable owner. The signed
  `Resume Scheduler.app` (`scripts/ResumeScheduler.swift`) runs
  `scripts/resume_schedule.py` so the grant names that app instead of Homebrew
  Python. `resume` queues each delayed launch as its own LaunchAgent.
- Verify a scheduled launch by running the real command and checking that the
  session opens. For example, `resume 1s grok -n "what model are you"`. The
  scheduler's tests passed when the first live Grok job still failed.
- A tab that `spawn-session` opens in the Rex session Workers closes itself once
  its session has ended. `rex-tab --spawned` tags the tab's shell with the
  session's id and the line it types. `.zshrc` sources `scripts/spawned-tab.zsh`
  only in a tagged shell, and that script asks agents' `bossman/bin/tab-may-close`
  when the line returns 0, or at the first prompt after a Rex restart cut the
  line off. The tab stays open when the line failed, when anyone typed anything
  else in the shell, or when no record shows that a lead ended the session or
  that session-guard gave it up. `~/.local/state/agents/spawned-tabs/<block>`
  says which. `rex-tab` without `--spawned` opens a tab that never closes itself.
- Tyler's phone lists each Claude session that has Remote Control on. `spawn-session` starts a worker with it off
  unless `leads on-phone` finds its name in agents' `leads.json`, as a lead or under `phone`. `/remote-control` in a
  session turns it on or off, and a resumed worker keeps that choice. Its questions still reach its lead, and
  `agent-send` still reaches it.
- Workers share the Mac and the project with other sessions. Get approval before
  installing, removing or downloading a tool on the Mac or adding a project
  dependency.
  - A worker is a session that `spawned-sessions.jsonl` (or a deputy's spawn file)
    records a lead or another session starting, unless its own name is a lead's, or
    a Codex, Grok or `claude -p` session that a lead or worker started.
  - The worker's own lead, a lead above it, or Tyler grants one thing for an hour
    with `approve-install <session> <what>...`, which appends to
    `~/.local/state/agents/install-approvals.jsonl`. Any other verified lead may
    grant only a named project dependency, which its `scope` field records.
    Queenspawn's pre-push hook reads the same file.
  - For a new project dependency the worker runs
    `compare-packages SESSION PACKAGE --compare MANIFEST OTHER JOB WITHOUT`.
    Pick OTHER by the job both packages do. Explain in WITHOUT how the standard
    library or doing without the package would work. For example, compare
    `rand` and `fastrand` for one bounded draw. Use an HTTPS URL followed by
    `@minimum-version` for Swift. Create the empty project manifest first.
  - Send the lead the results and the printed approval command. The lead judges
    the fit and the cost. No line count decides it. The command measures both
    choices again and records the comparison only if the results still match.
    Only that manifest gets the grant. Tool grants never cover dependencies.
  - Each choice starts with the project's lock in a temporary directory.
    Counts include source files in tests and examples, skip blank lines and
    whole-line `//` or `#` comments, and count lines mentioning unsafe operations.
    Native code and build files are identified by filename. Python uses source
    archives when available. SwiftPM evaluates manifests during resolution.
  - No approval is needed to upgrade an installed tool or a dependency the project
    already lists, even across major versions, if it comes from the same registry or
    Homebrew tap. This exemption excludes git addresses, local paths and forks.
  - In a folder with no `package.json` above it, an npm package installed globally
    or run with `npx` needs no approval either.
  - heavy-guard sources `.claude/hooks/command-rules.sh` for any command that names
    a package manager or download tool, and `manifest-guard.sh` checks edits of a
    Cargo.toml, package.json, Package.swift, pyproject.toml, requirements*.txt,
    Brewfile or the approval file. Claude
    Code runs it only for those paths, through each hook entry's `if`.
- command-rules.sh denies every session `git commit --no-verify` or `-n`,
  `git push --no-verify`, a `core.hooksPath`, `user.name` or `user.email` override,
  a `diff.external` change, killing gpg-agent.
- Only a Bossman's own session can change GitHub rulesets or branch protection
  through `gh api` or `curl`. Its subagents can't.
- The hook denies every session quitting Google Chrome.
- `sfltool dumpbtm` puts an admin-password dialog in front of Tyler. The hook denies
  it to every session.
- The hook denies a worker turning sound on on the agent Mac.
- A short SHA makes `gh run list --commit` return nothing and exit 0. The hook
  denies that use to every session.
- The worker that pushed watches its own CI. The stuck scan reports push failures.
  The hook denies workers and subagents any `gh run watch` and directs them to
  `ci-wait <commit>`. It denies leads a backgrounded `gh run watch`, a loop over
  `gh run list` or `view`, and any Monitor of a run.
- Every line of a streaming Monitor wakes the session. The hook denies every session
  a Monitor that streams with `tail -f` or `grep --line-buffered`.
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
- Keep worker completions quiet. The `com.tylerlaprade.rex-tabs` LaunchAgent
  runs `scripts/review_steps.py` to reopen unfinished Review steps and
  `scripts/rex-mute-workers.lua` to mute worker tabs and close emptied Rex groups other
  than the standing ones it lists. A group such as "Projects (remote)" shows no tabs but
  holds the programs of tabs on the other Mac, so never close one by hand. In each connected app it mutes a tab outside
  Bosses, Leads and “Needs you” once, when a program first reports a status. Leave
  command-only tabs alone. They often close before the mute arrives, and each failed
  mute shows Tyler a pop-up. Rex retains mutes across reconnects and relaunches. The
  log is `~/Library/Logs/rex-tabs.log`.
- Play Done where Tyler sits. Turn it on in the Air's Rex app, which shows the Pro's
  tabs too, so a Pro lead's Done plays on the Air. Keep Done off on the closed Pro
  where someone may be sleeping. Set `done.playsSound` in
  `Workspace.programActivityStatusPreferences` under `com.superlogical.rex` on each
  Mac. The defaults sync skips that JSON.
- Error stays quiet. Blocked plays for question dialogs and “Needs you”. Claude Code
  and Codex turn off their own local terminal bells.
