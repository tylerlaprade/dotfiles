# Agent instructions

`.agents/AGENTS.md` holds the shared rules. It is symlinked to
`~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`,
`~/.grok/rules/agents.md` and, through the config tree, `~/.config/muse/AGENTS.md`.

Antigravity reads `~/.gemini/GEMINI.md` and `~/.gemini/config/AGENTS.md`.
The app settings sync splits the shared source between them at a rule boundary
to stay within [Google’s file limit](https://antigravity.google/docs/rules/).
Edit `.gemini/antigravity-cli/presentation.md` for Antigravity’s reply style.
The sync watches both sources and rebuilds the two files on each Mac.

Claude Code has no user-level `AGENTS.md`, which is why its copy is
still named `CLAUDE.md`. Keep that link target out of this repo's `.claude/`:
Claude Code treats a `.claude/CLAUDE.md` in the working tree as project
instructions, which can shadow this repo's `AGENTS.md` under the default settings.

`AGENTS.md` at the root holds notes for working in this repo: which live files
are symlinks and which are copies, deliberate macOS settings that look like
bugs, and the like. See [instruction coverage](instruction-coverage.md) for
how each client discovers it, which limits apply and what the checks prove.

Comments do not hide anything. Claude Code strips `<!-- ... -->` out of these
files, but Codex, Grok, Antigravity, and opencode all pass it straight to the
model.

`.agents/AGENTS.md` names no harness's models, tools, or settings: Codex has
its own model tiers, and a Claude model name there misleads every other
agent. Rules that only Claude can follow live in `.claude/rules/claude-code.md`,
which Claude Code loads from `~/.claude/rules/`.

No instruction file sets a policy for which model or effort a subagent gets.
The invoking agent picks per task and says what it picked; a written default,
even a minimal one, biases choices nobody can see. The hard limits are hooks,
not prose: `subagent-model-guard.sh` makes every Agent call and workflow
agent name its model and keeps Fable off workflow fan-out. e8a602f removed the
`CLAUDE_CODE_SUBAGENT_MODEL` pin for the same reason; that variable overrides
every per-call choice.
