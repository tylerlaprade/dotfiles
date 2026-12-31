# Which instructions reach a session?

Start with [the shared source and its destinations](agent-instructions.md).
A correct link proves which bytes a client can read. A prompt or request record
can show which bytes the client included. Neither proves a model followed them.

## Checking a change

From the dotfiles checkout, run `scripts/sync/instruction_coverage.py`.
The full daily sync runs the same check after upgrades, links and settings.
Its existing failure reporter sends changed findings to the ledger. The
settings watcher, shell, launchers and prompt hooks do no extra work.

The audit checks the global links, both rendered Antigravity files, local
settings and top-level checkouts under `~/Code`, including linked worktrees.
Git supplies tracked and nonignored untracked paths. A tracked guide missing
on disk, a broken link, blank text or invalid UTF-8 fails. A checkout without
a guide can legitimately have none. Ignored files, external workspaces and
a guide already removed from Git need separate review.

Use the committed check from a project gate that requires a root guide.

```sh
~/.local/share/dotfiles/current/scripts/sync/instruction_coverage.py --project "$PWD"
```

This checks the checkout or an unpacked snapshot against the carried Codex
setting and Antigravity file limit. It reports the largest discovered
Antigravity chain. To check a particular Antigravity launch, use
`--workspace "$PWD"` in place of `--project "$PWD"` and repeat
`--add-dir DIR` for each added directory. This counts a shared path once.

Every push runs `--snapshot` in the quick checks to validate carried settings
and the committed dotfiles guides. The tests cover local tracked Codex chains,
delivery wiring and failure cases. Existing Antigravity
workspace overflows belong to the affected projects. The daily audit and
project command report them without exempting any known path.

## Evidence by client

- [Codex](https://developers.openai.com/codex/guides/agents-md/) reads the
  personal guide separately. Project files share one byte budget from the
  repository root through the launch directory. An override replaces the
  ordinary file in its own folder. Even an empty project override hid the
  regular file in an offline trial. The daily check renders a disposable
  nested project at exactly the live byte limit with `codex debug prompt-input`.
  It compares the full shared text, root and selected child in order. Only
  the shared link and size setting enter the temporary Codex home. The audit
  flags alternate discovery settings in project and worker profiles.
  Existing worker startup records also carry these instructions.
  `--ignore-user-config` or a zero project budget alone can still leave
  personal instructions in a scripted run. An intentionally empty isolated
  home in an evaluation has different expectations.
- [Claude Code](https://code.claude.com/docs/en/memory) uses the personal
  CLAUDE.md and rules. The built-in AGENTS plugin here selects both project
  formats, CLAUDE first at each level. A past API request record contained the
  full then-current personal, Claude-specific and dotfiles guides in order.
  Deeper guides can arrive when Claude reads a file there. Bare launches,
  disabled plugins, exclusions, managed settings and some subagents can
  change coverage. The audit checks the configured plugin, exclusions and links.
- Grok's installed **Project Rules** manual describes home rules followed by
  trusted project ancestors from the root down, all matching names per
  directory, with no per-file character cutoff. Gitignored files and links
  outside the checkout can be skipped. Other folders can be discovered on
  demand. The audit checks the native rule link and the Claude compatibility
  setting. A subagent may receive compacted project instructions.
  No live Grok request or signed-in inspection is part of the check.
- [OpenCode](https://opencode.ai/docs/instructions) uses its global AGENTS
  file if present, otherwise the Claude link. The installed instruction
  loader also selects that fallback. Project files run from the working
  directory outward toward home, AGENTS before CLAUDE at each level.
  Reading a different folder can add instructions. The audit flags a new
  global file shadowing the fallback. Server environment switches, additional
  configured instructions and the final model input remain unmeasured.
- [Antigravity discovery](https://antigravity.google/docs/customization-discovery/)
  checks each workspace and its ancestors through the repository root.
  Opening a child file alone does not load the child guide. The checker
  covers AGENTS.md, GEMINI.md, their .agents counterparts and direct rule
  files. Frontmatter, manifests and inline includes need review. The
  [file limit](https://antigravity.google/docs/rules/) applies to expanded
  UTF-8 bytes. CLI logs have recorded both global and workspace truncation.
  The separate 20,000-token budget can turn the largest active rules into
  pointers. The reported bytes per token are what the full source would
  need to fit before wrappers. There is no verified offline token count.
  A successful check cannot certify inline delivery. In dotfiles the shared
  source itself is also a workspace rule, distinct from the generated files.
- Muse Code has a native global link to the shared source. Older retained
  `run_context_messages` show a user rules block via the Claude fallback
  followed by root and child AGENTS blocks. The installed client names
  AGENTS before CLAUDE and gives deeper rules precedence. The audit checks
  the native link. Current selection, trust, headless behavior and any
  truncation boundary have no fresh request receipt.

## After a change of client

The session inventory in `scripts/agent_session.py` selects the coverage test.
For a new client, document discovery, inspect the delivered text where
possible, and add a test that fails when a required input disappears.

Try the new client on both Macs. Check what Enter does while work is in
progress and how to steer, queue a message or interrupt. Read a long reply,
scroll back and check the tab title, context and usage indicators, and
notifications. Check what data the client shares and whether it can spend
paid credits when the included quota runs out.

Compare what each client does with Tyler's confirmed choices. Similar
settings can have different effects. Leave undecided preferences alone
and record any unsupported behavior without holding up setup.

For clients without the offline render check, `REVIEWED` records which
installed releases the evidence covers. It never controls installation.
Recheck the loader and any available local request records on a version
change before updating the entry. Check both ends and the interior of each
file, including nested projects, in the actual launch mode. Keep private
records local. Never treat a model's description as delivery evidence.

A root launch, a worker with a different starting directory, a headless
invocation and a resumed conversation may have different inputs. Compare a
retained request against the source revision when it was made. A fresh
render cannot establish that an earlier session refreshed its context.
