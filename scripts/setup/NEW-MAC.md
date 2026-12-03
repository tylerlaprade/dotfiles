# Setting up another Mac

The checklist for moving work from one Mac to another, in the order Tyler does
it. **His** marks a step only Tyler can do: a sign-in, a password, a permission
dialog. **Automatic** marks a step a script does, or that an agent session on
the old Mac runs over SSH once Remote Login is on.

## Which role the new Mac gets

`machines.conf` gives each Mac one role, and exactly one Mac is `personal`.

- `agent` hosts the agent sessions and the builds: Xcode and Fondly, Rex,
  session-guard, Claude Code, Codex, Grok, the `heavy` gate and every command in
  `scripts/bin`. It leaves out what only the Mac Tyler types on needs.
- `personal` adds Hex and its OpenCode service, Kanata, the kid trackpad lock,
  Brave, AltTab, Homerow, Monologue, Discord, Zoom and Ghostty, and it is the
  only Mac that writes its live macOS settings into this repo.

The steps below give the new Mac `agent`, as the two-Mac split was designed on
November 25, 2026, and the old Mac stays `personal`. To make the new Mac the
one Tyler types on instead, swap the two roles in `machines.conf` and run
`install.sh` on it again, then do the steps under "Only on the personal Mac".
`Brewfile.personal` has no caddy, cargo-nextest, hk or pkl, so a personal Mac
that also runs QueenspawnGames and Rust builds needs those four installed by
hand or moved to the shared `Brewfile` first.

## The steps

1. **His.** Finish Apple's setup on the new Mac with the account name `tyler`,
   so every path matches the old Mac's, and sign in to iCloud. Then turn on
   System Settings > General > Sharing > Remote Login.
2. **Automatic.** On the old Mac, find the new Mac's name with
   `dns-sd -B _ssh._tcp` and `dns-sd -L "<name>" _ssh._tcp`, add
   `<LocalHostName>   agent` to `machines.conf`, commit and push. `install.sh`
   stops on a Mac the table does not list.
3. **His.** In Terminal on the new Mac, paste both lines. The first lets the
   old Mac's SSH key in, and the second installs everything.

   ```sh
   mkdir -p ~/.ssh && curl -fsSL https://github.com/tylerlaprade.keys >> ~/.ssh/authorized_keys
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/tylerlaprade/dotfiles/master/bootstrap.sh)"
   ```

   It asks for the Mac's password, for Return when Homebrew starts, and for the
   GitHub sign-in in the browser, with the one-time code already copied. Its
   closing list says the Developer ID identity is missing; step 6 brings it.
4. **Automatic.** As soon as `/opt/homebrew/bin/rsync` exists on the new Mac,
   run on the old Mac:

   ```sh
   ssh -o StrictHostKeyChecking=accept-new tyler@<new mac> true
   ~/Code/dotfiles/scripts/setup/carry-keys-and-settings.sh tyler@<new mac>
   ```

   It copies keys and settings only: the signing identities, `~/Keys`,
   `~/.appstoreconnect`, the provisioning profiles, `~/Pictures/Fondly`, the
   SSH settings (each Mac keeps its own SSH key), GPG keys, fonts, shell
   history, the Codex and Grok settings (Codex's hook trust entries are in its
   `config.toml`), three Claude Code `/config` choices, Hex's settings and
   OpenCode's service settings. Projects, `~/Documents` and `~/Desktop` stay
   on the old Mac; clone a project where it is wanted.
5. **His.** On the old Mac, type its password in each keychain dialog that
   step 4 opens, one per signing identity, up to three: Developer ID
   Application, Apple Development and Apple Distribution.
6. **His.** When steps 3 and 4 have both finished, in Terminal on the new Mac:

   ```sh
   ~/Code/dotfiles/scripts/setup/restore.sh
   ```

   Type the new Mac's password once, at `password to unlock`, and answer `y`
   to remove the copy.
7. **His.** Sign in, in one sitting:
   - Claude Code: run `claude`, then `/login`.
   - Codex: `codex login`.
   - Grok: run `grok` and sign in in the browser.
   - ChatGPT app: sign in, then pair the phone for Codex in Settings >
     Connections > Control this Mac or PC.
   - Chrome: sign in, then add the Claude and ChatGPT extensions.
   - Rex Beta: install it from its invite and sign in.
   - Antigravity (`agy`), CodeRabbit (`coderabbit auth login`) and Muse:
     install each by hand and sign in.
   - App Store: install Xcode and open it once. Signing needs no Apple ID in
     Xcode until a build goes onto the phone.
8. **Automatic.** Over SSH, finish and check:
   - `/opt/homebrew/bin/python3 ~/Code/dotfiles/scripts/resume_schedule.py install`,
     which step 3 could not sign.
   - `security find-identity -v -p codesigning` lists all three identities.
   - `git -C ~/Code/dotfiles remote set-url origin git@github.com:tylerlaprade/dotfiles.git`,
     because `bootstrap.sh` clones over HTTPS.
   - `session-guard status`, after Rex Beta is installed; `install.sh` already
     ran `session-guard install --terminal rex`.
   - `claude plugin list` shows `pyrefly-lsp@dotfiles`, `sent-time@dotfiles`
     and `tool-colors@claude-tool-colors`, which `settings.json` enables. Install
     a missing one with `claude plugin install <name>`.
   - Start Codex once. If it asks to review hooks, approve the ones from
     `~/.codex/hooks.json`, heavy-guard among them.
   - `xcodebuild -downloadPlatform iOS`, then Fondly's
     `Distribution/check-testflight-signing.sh`. Fondly's `DISTRIBUTION.md`
     names the Xcode version.
   - `heavy` gives a 16 GB Mac two slots; it needs no setup.

## What stays on the old Mac

- Every Claude Code, Codex and Grok session and transcript. Each CLI signs in
  fresh on the new Mac and starts its own history.
- State kept machine-local on purpose, which starts empty: Bossman's stuck
  scan and ask sweep and the `heavy` slots, all in the per-user cache folder,
  and the sync bases in `~/.local/state/dotfiles-sync`.
- Launch agents their own projects installed by hand: `games.queenspawn.backup`,
  `games.queenspawn.check-in`, `games.queenspawn.check-in-resume` and
  `io.nulspace.backup`. Move one by copying its plist from
  `~/Library/LaunchAgents` and unloading it on the old Mac, so a backup never
  runs on both.
- The photos Matatirtha's reference folder no longer holds. Its `MANIFEST.json`
  and `restore-photos.py` come with any copy of `~/Code/matatirtha-reference`, and the
  script exports any photo again from the Photos library once iCloud Photos has
  synced there.

## Only on the personal Mac

These apply when a Mac takes the `personal` role.

- **Automatic.** `install.sh` installs OpenCode and the launch agent that
  keeps its service up, and `restore.sh` puts back Hex's `settings.json`
  (settings, vocabulary and labs) and OpenCode's `opencode.jsonc` and
  `service.json`, which holds `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`.
- **His.** Install Hex and Avec by hand, and give Hex the microphone and
  Accessibility when it asks.
- **His.** Sign OpenCode in to its three providers with `opencode auth login`:
  Claude Agent, OpenAI and xAI (SuperGrok). Hex's rewrite runs through them.
- **His.** Allow `~/.local/bin/kanata` in Input Monitoring and Accessibility,
  and the Karabiner driver in Login Items & Extensions > Driver Extensions.
- **His.** Allow `python3` (`/usr/bin/python3`) in Accessibility. It is the
  kid trackpad lock.
- **His.** Enter the Brave sync code, and sign in to Monologue. Its notes
  export stays in the old Mac's `~/Documents/monologue-notes-export`.
