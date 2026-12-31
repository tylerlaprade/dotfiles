# Setting up another Mac

The checklist for moving work from one Mac to another, in the order Tyler does
it. **His** marks a step only Tyler can do: a sign-in, a password, a permission
dialog. **Automatic** marks a step a script does, or that an agent session on
the old Mac runs over SSH once Remote Login is on.

## Which role the new Mac gets

`machines.conf` gives each Mac one role, and exactly one Mac is `personal`.
Every Mac gets the same setup: the apps, settings, keyboard remapping and
dictation Tyler uses at any Mac he sits at. The roles differ only where the
Macs do:

- `personal` keeps the weekly Messages attachment prune for its small disk
  and the ChatGPT app. Limbic's consolidation job stays off until Limbic comes
  back.
- `agent` keeps its sound muted, stays awake with the lid closed, and runs
  Bossman Mini and Queenspawn's backup, Monday check-in and social trends jobs.

Both Macs carry their settings changes to each other through this repo. The
steps below give the new Mac `agent`, and the old Mac stays `personal`. To
make the new Mac the personal one instead, swap the two roles in
`machines.conf` and run `install.sh` on it again.

## The steps

1. **His.** Finish Apple's setup on the new Mac with the account name `tyler`,
   so every path matches the old Mac's, and sign in to iCloud. Then turn on
   System Settings > General > Sharing > Remote Login. `install.sh` makes it
   accept SSH keys only, which is all the steps below use.
2. **Automatic.** On the old Mac, find the new Mac's name with
   `dns-sd -B _ssh._tcp` and `dns-sd -L "<name>" _ssh._tcp`, add
   `<LocalHostName>   agent` to `machines.conf`, commit and push. `install.sh`
   stops on a Mac the table does not list.
3. **His.** In Terminal on the new Mac, paste both lines. The first lets the
   old Mac's SSH key in, and the second installs Rex, then asks to be run
   again inside Rex, so the macOS permissions it walks through (Full Disk
   Access, App Management, Automation for System Events) go to the terminal
   he'll keep using. It opens each pane in turn beside the app to drag in.

   ```sh
   mkdir -p ~/.ssh && curl -fsSL https://github.com/tylerlaprade.keys >> ~/.ssh/authorized_keys
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/tylerlaprade/dotfiles/master/bootstrap.sh)"
   ```

   It asks for the Mac's password, for Return when Homebrew starts, and for the
   GitHub sign-in in the browser, with the one-time code already copied, then
   adds this Mac's own SSH key to GitHub and clones the private repos,
   `dotfiles-private` and `tylerbench`, into `~/Code`. After that first password, sudo asks
   for Touch ID instead. Setup installs Playwright’s headless Chromium for
   screenshots and browser tests. Its closing list says
   the Developer ID identity is missing; step 6 brings it.
4. **Automatic.** Both Macs need Homebrew rsync 3.5.3 or newer. Run
   `brew upgrade rsync` on either Mac with an older version. Then run on the old Mac:

   ```sh
   ssh -o StrictHostKeyChecking=accept-new tyler@<new mac> true
   ~/Code/dotfiles/scripts/setup/carry-keys-and-settings.sh tyler@<new mac>
   ```

   It copies keys and settings only: the signing identities, `~/Keys`,
   `~/.appstoreconnect`, the provisioning profiles, `~/Pictures/Fondly`, the
   SSH settings (each Mac keeps its own SSH key), GPG keys, fonts, shell
   history, Codex's key bindings and command rules, Grok's pager settings, two
   Claude Code `/config` choices, Hex's settings and OpenCode's service settings.
   Step 3 gives Codex its other settings, from
   `scripts/setup/codex-settings.json`. Projects, `~/Documents` and `~/Desktop` stay
   on the old Mac; clone a project where it is wanted.
5. **His.** On the old Mac, type its password in each keychain dialog that
   step 4 opens, one per signing identity, up to three: Developer ID
   Application, Apple Development and Apple Distribution.
6. **His.** When steps 3 and 4 have both finished, in Terminal on the new Mac:

   ```sh
   ~/Code/dotfiles/scripts/setup/restore.sh
   ```

   Type the new Mac's password once, at `password to unlock`. It asks nothing
   else: it checks that every file, signing identity and GPG secret key is in
   place, adds GitHub's published host keys for `ssh.github.com:443`, and then
   removes the copy, which holds private keys in plain files. If a check fails,
   it keeps the copy and says why. Last, it proves each carried thing works:
   `codesign` with each identity, GitHub over SSH, a GPG-signed commit, and the
   GitHub CLI's sign-in. The first signed commit may ask for the GPG
   passphrase; save it in the keychain. Any that fails is named at the end.
7. **His.** Sign in, in one sitting:
   - Claude Code: run `claude`, then `/login`.
   - Codex: `codex login`.
   - Grok: run `grok` and sign in in the browser.
   - Brave: add [Browse](https://chromewebstore.google.com/detail/mfnicocicmmlkpjnaffgihfjhdgjkdjg).
     Run `browse pair` and enter its code in the extension. The daily sync
     selects Brave once paired.
   - Rex: sign in. Setup installs it from its public update feed. Then finish
     its Tailscale sign-in, from the link `rex server status` shows: the
     synced Rex settings turn its tailnet node on, and the other Macs reach
     this one through it.
   - Antigravity (`agy`) and CodeRabbit (`coderabbit auth login`): sign in;
     setup installs both.
   - Muse Code: run `muse` and sign in. Setup installs it and carries its
     settings; its browser sign-in connects the CLI's credential automatically.
     If Meta returns a billing error, check billing in that account.
   - Sign in to the App Store so Homebrew can install TestFlight and
     Transporter. On the agent Mac, setup also installs the newest Xcode
     this macOS runs and names the macOS update a newer one needs.
     Signing needs no Apple ID in Xcode until a build goes onto the phone.
8. **Automatic.** Over SSH, finish and check:
   - After Rex sign-in, the agent sets the Mac to follow Rex Home and
     adds it there once by a unique label and its Rex HTTPS address.
     With outbound Tailscale and owner-only access enabled, the agent runs
     `scripts/setup/rex_peers.py NEW PEER …` on Home with the new label
     and the other authorized followers' labels, then verifies each
     device can reach the others with `rex hosts check`.
   - `/opt/homebrew/bin/python3 ~/Code/dotfiles/scripts/resume_schedule.py install`,
     which step 3 could not sign.
   - `git -C ~/Code/dotfiles remote set-url origin git@github.com:tylerlaprade/dotfiles.git`,
     because `bootstrap.sh` clones over HTTPS.
   - `session-guard status`, after Rex Beta is installed; `install.sh` already
     ran `session-guard install --terminal rex`.
   - `claude plugin details <name>` prints the components of
     `pyrefly-lsp@dotfiles`, `sent-time@dotfiles` and
     `tool-colors@claude-tool-colors`, which `settings.json` enables; a plugin
     that did not load says it is not found. `claude plugin list` no longer
     lists them. Install a missing one with `claude plugin install <name>`.
   - Start Codex once. If it asks to review hooks, approve the ones from
     `~/.codex/hooks.json`, heavy-guard among them.
   - On the agent Mac, run `xcodebuild -downloadPlatform iOS`, then Fondly's
     `Distribution/check-testflight-signing.sh`. Fondly's `DISTRIBUTION.md`
     names the Xcode version.
   - `heavy` needs no setup.

## What stays on the old Mac

- Every Claude Code, Codex and Grok session and transcript. Each CLI signs in
  fresh on the new Mac and starts its own history.
- State kept machine-local on purpose, which starts empty: the supervision
  state (Bossman's stuck scan, ask sweep, prompt holds and watchers) in
  `~/.local/state/agents`, the sync bases in `~/.local/state/dotfiles-sync`,
  and `heavy`'s line and job records in the per-user cache folder.
- Launch agents their own projects installed by hand, such as
  `io.nulspace.backup`. Move one by copying its plist from
  `~/Library/LaunchAgents` and unloading it on the old Mac, so a backup never
  runs on both.
- The photos the private photo reference folder no longer holds. Its `MANIFEST.json`
  and `restore-photos.py` come with any copy of that folder, and the
  script exports any photo again from the Photos library once iCloud Photos has
  synced there.

## After setup, on every Mac

- **Automatic.** `install.sh` can run again at any time, from a terminal or by
  an agent with none: it installs what the repo added, upgrades everything to
  its latest release, and leaves settings changed on this Mac as they are. The
  daily sync runs the same upgrades. Run from Workers, Named or by an agent, a step
  that needs him, such as a sudo or a sign-in, opens as its own tab in Rex's
  "Needs you" session and closes when he's done with it.
- **Automatic.** `install.sh` installs Hex from its dev channel, OpenCode and
  the launch agent that keeps its service up, and Kanata, and walks through
  Kanata's Input Monitoring and Accessibility. The daily sync carries Hex's
  settings and `~/.config/hex`, and its vocabulary through `dotfiles-private`,
  and `restore.sh` puts back Hex's
  `settings.json` (settings, vocabulary and labs) and OpenCode's
  `opencode.jsonc` and `service.json`, which holds
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`.
- **His.** In Privacy & Security > Accessibility, allow Full Screen
  (`~/Applications/Full Screen.app`) to put new windows in their own
  full-screen Space when they first come to the front. Setup starts the
  helper after permission is granted. Leaving full screen keeps that
  window out of full screen.
- **His.** Open AltTab, Homerow, Hex, Monologue and Avec once. Each asks for
  its own permissions, Hex for the microphone and Accessibility. Leave Hex's
  Launch at Login off. Its launch agent starts it with a rolling backup of
  five recordings. The other apps start at login themselves.
- **His.** Sign OpenCode in to its three providers with `opencode auth login`:
  Claude Agent, OpenAI and xAI (SuperGrok). Hex's rewrite runs through them.
- **His.** Allow the Karabiner driver in Login Items & Extensions > Driver
  Extensions when `kanata-setup` stops for it, then run `install.sh` again.
- **His.** Enter the Brave sync code, and sign in to Monologue. Its notes
  export stays in the old Mac's `~/Documents/monologue-notes-export`.
- **Automatic.** On a new Mac, the setup agent checks whether Brave carried
  over the old Mac's tab layout. If it didn't, the agent matches it in
  Settings > Appearance and verifies that the tabs appear on the same edge.
- **His.** Confirm the default apps when it suits him: Brave for the web,
  Avec for mail, TextEdit for text and script files. `install.sh` lists the
  changes that wait, and `scripts/sync/sync-macos-defaults.py
  --confirm-default-apps` makes them, with a macOS dialog for each.
- **Automatic.** `install.sh` walks through Accessibility for `python3`
  (`/usr/bin/python3`), which the kid trackpad lock runs on.

## Session Guard and cw updates

`install.sh` uses `cargo install --git` for the first install of each tool
when Cargo's installed list lacks it. The daily `com.tylerlaprade.sync-dotfiles`
job runs `scripts/sync/upgrade-tools.sh`. For these two tools it runs
`cargo install --git` with the system Git client when the installed source
matches the setup URL. Cargo skips a build when the commit is unchanged.
Local builds stay in place.
Routine updates of Session Guard and cw through that job require no new
approval from Tyler.

Before reporting an update as blocked, check these on the affected Mac:

1. Run `cargo install --list` and `command -v cargo-install-update`. Check that
   each tool has a `https://github.com/tylerlaprade/...` source and that the
   updater is available. A tool listed with a local filesystem source, such as
   a cw development build, is outside the Git updater's inventory. An absent
   tool belongs to first-time setup.
2. In `~/Library/Logs/sync-dotfiles.log`, find the latest full sync and its
   `Cargo crates` section. Check whether Cargo skipped the tool, found it
   current, rebuilt it, or reported a fetch or build error. If the section is
   missing, check whether the daily job reached the upgrade step with
   `launchctl print "gui/$(id -u)/com.tylerlaprade.sync-dotfiles"` and the log.
3. Run `heavy install-session-guard` to install the latest published commit
   by hand. Setup and the daily upgrades use that same command.
   After a Session Guard rebuild, look for `Session recovery signature` and
   `Session recovery: session-guard install-hooks`. The installer signs the
   rebuilt executable with the Developer ID Application identity before
   refreshing the hooks. `install-hooks` also reloads the recovery daemon
   when it is already running. An unchanged executable skips both steps.
   Check for signing or hook errors separately from Cargo errors. Use
   `codesign -dv --verbose=4 "$(command -v session-guard)"` to inspect the
   installed signature and `session-guard status` to check whether recovery
   is running. Setup step 6 verifies the signing identity when bringing up
   another Mac.
