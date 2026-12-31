---
name: recall
description: >
  Search and read past Claude Code, Codex, Grok, Antigravity, Muse Code, and OpenCode session
  transcripts. Use whenever the answer depends on something said or done outside the
  current context: an earlier discussion, decision, or promise, or another agent's
  session. Triggers on /recall.
metadata:
  author: tylerlaprade
  upstream: arjunkmrm/recall
  fork: diverged from upstream 0.2.2
  version: "0.16.0"
  license: MIT
---

# /recall — Search Past Agent Sessions

Search all past Claude Code, Codex, Grok, Antigravity, Muse Code, and OpenCode sessions
using full-text search with BM25 ranking.

## Usage

```bash
~/.claude/skills/recall/scripts/recall.py [QUERY] [--project PATH] [--days N] [--source claude|codex|grok|antigravity|muse|opencode] [--limit N] [--no-tools | --tools-only] [--reindex] [--host HOST|all]... [--json] [--forget SESSION_OR_FOLDER]
```

## Examples

```bash
# Simple keyword search
~/.claude/skills/recall/scripts/recall.py "bufferStore"

# Phrase search (exact match)
~/.claude/skills/recall/scripts/recall.py '"ACP protocol"'

# Boolean query
~/.claude/skills/recall/scripts/recall.py "rust AND async"

# Prefix search
~/.claude/skills/recall/scripts/recall.py "buffer*"

# Filter by project and recency
~/.claude/skills/recall/scripts/recall.py "state machine" --project ~/my-project --days 7

# Search only Claude Code sessions
~/.claude/skills/recall/scripts/recall.py "buffer" --source claude

# Search only Codex sessions
~/.claude/skills/recall/scripts/recall.py "buffer" --source codex

# Search only Grok sessions
~/.claude/skills/recall/scripts/recall.py "buffer" --source grok

# Search only Antigravity (agy) or OpenCode sessions
~/.claude/skills/recall/scripts/recall.py "buffer" --source antigravity
~/.claude/skills/recall/scripts/recall.py "buffer" --source opencode

# Search only tool calls: which session ran a command, messaged someone, or called a tool
~/.claude/skills/recall/scripts/recall.py '"rex session new"' --tools-only
~/.claude/skills/recall/scripts/recall.py '"SendMessage: Queen"' --tools-only
~/.claude/skills/recall/scripts/recall.py '"computer-use"' --tools-only

# Search only what was said, leaving tool calls out
~/.claude/skills/recall/scripts/recall.py "buffer" --no-tools

# Force reindex
~/.claude/skills/recall/scripts/recall.py --reindex "test"

# Search this Mac and the Air (a Rex host; `rex hosts` lists them), or every Rex host
~/.claude/skills/recall/scripts/recall.py "buffer" --host air
~/.claude/skills/recall/scripts/recall.py "buffer" --host all
```

## Windows and other Rex hosts

On Windows, install Python Install Manager and Python 3.14 or newer and put
the skill in `$HOME\.agents\skills\recall`. Run it in PowerShell with
`pymanager.exe exec '-V:>=3.14' -X utf8 "$HOME\.agents\skills\recall\scripts\recall.py" "query"`.
Use the same launcher for `read_session.py`.

`--host Windows` searches the Rex host named Windows in addition to the
local index. Rex runs Recall directly on each host in a terminal block
without a window. Only the results come back. Each result names its host.
Run `read_session.py` on that host to open the transcript.

## Copies of other Macs

A plain search can find another Mac's conversations even while that Mac is asleep or
away. A tag like `[claude on air]` identifies the source. A copy only covers what
the last successful copy from that Mac captured.

Use `--host` to search a host's live index instead. Recall leaves out that host's
copied results.

Only the always-on Mac (the `agent` role in `scripts/setup/machines.conf`) keeps
copies. Other Macs search it live through Rex as part of a plain search. If they
can't reach it, Recall reports that on stderr and exits 4.

On the always-on Mac, `com.tylerlaprade.recall-mirror` runs `scripts/mirror.py` at
login and every 30 minutes. It copies other Rex hosts' transcripts into
`~/.local/state/recall/hosts/<host>/` with the same paths relative to each home
folder. Run `scripts/mirror.py [--host HOST]` there to copy now.

## Tool Calls

Each tool call is indexed as a row of its own, beside what was said, and a
result that matched one shows `[tool]` at the start of its excerpt. The row
holds the tool's name, then a short form of its input, capped at 1,000
characters:

- `Bash`, and each source's shell tool: the command.
- `Read`, `Edit`, `Write`, and each source's file tools: the path.
- `SendMessage`: who it went to, its summary, and the message.
- `Agent`: the subagent type, the description, and the first 500 characters of the prompt.
- `Skill`: its name and args. `AskUserQuestion`: the questions.
- An MCP tool or any other: its name and its input as JSON. An MCP call keeps
  Claude Code's name for it, such as `mcp__computer-use__click`, and Codex's
  are named the same way.

Tool results are left out. A call that was denied or failed gets one line
instead: `denied: KIND` with Claude Code's denial kind (such as
`permission-rule` or `user-rejected`), or `error`. Codex and OpenCode put the
tool's name first, as in `CommandExecution error`. Grok and Muse Code tool
rows carry no failure marker.

Tool calls are searched by default. `--no-tools` searches only what was said,
and `--tools-only` searches only tool calls.

## Query Syntax (FTS5)

- **Words**: `bufferStore` — matches stemmed variants (e.g., "discussing" matches "discuss")
- **Phrases**: `"ACP protocol"` — exact phrase match
- **Boolean**: `rust AND async`, `tauri OR electron`, `NOT deprecated`
- **Prefix**: `buffer*` — matches bufferStore, bufferMap, etc.
- **Combined**: `"state machine" AND test`
- **Hyphens**: `claude-code` is split into `"claude" "code"`, since FTS5 reads a bare `-` as NOT. Quote the phrase to search it exactly.

## Exit Codes

The callers are agents, not people, so the process says why there is nothing
to show:

- `0` — results found.
- `1` — no results: the query matched nothing, or the index is empty.
- `3` — the index could not be opened or migrated. This is not the same as
  empty. A caller that cannot read the index must report "unknown", never
  "nothing exists".
- `4` — degraded: some session files could not be read while indexing, or
  a machine named with `--host` could not be searched, so whatever came back —
  results or their absence — was drawn from a partial index. A caller that gets a 4 must not conclude "nothing exists" either.
  The skipped files are named on stderr, ten at most, then a count of the
  rest.
- `5` — `read_session.py` only: the transcript file behind a search result no
  longer exists. The index still holds the session's text, so `recall.py`
  keeps listing it, marking its `File:` line `(transcript gone)`. A caller
  that gets a 5 should not conclude the session never happened.

## After Finding a Match

To resume a session, `cd` into the project directory and use the appropriate command:

```bash
# Claude Code sessions [claude]
cd /path/to/project
claude --resume SESSION_ID

# Codex sessions [codex]
cd /path/to/project
codex resume SESSION_ID

# Grok sessions [grok]
cd /path/to/project
grok --resume SESSION_ID

# Antigravity sessions [antigravity]
cd /path/to/project
agy --conversation SESSION_ID

# OpenCode sessions [opencode] — the id after the "#" in the File: line
cd /path/to/project
opencode --session SESSION_ID

# Muse Code sessions [muse]
cd /path/to/project
muse resume SESSION_ID
```

Each result includes a `File:` path. Use it to read the raw transcript (auto-detects format):

```bash
~/.claude/skills/recall/scripts/read_session.py <File-path-from-result>

# With each tool call after the turn that made it, as the index holds it
~/.claude/skills/recall/scripts/read_session.py --tools <File-path-from-result>
```

If results are missing `File:` paths, run `--reindex` to backfill.

## Notes

- Index is stored at `~/.recall.db` (SQLite FTS5, auto-migrated from `~/.claude/recall.db`), with `~/.recall.db.lock` serializing index updates across concurrent sessions. On Windows the index inherits the user profile's file permissions.
- Indexes `~/.claude/projects/` (Claude Code), `~/.codex/sessions/` (Codex, its compressed `.jsonl.zst` rollouts included),
  `~/.grok/sessions/**/chat_history.jsonl` (Grok),
  `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl`
  (Antigravity), `~/.local/share/muse/sessions/YYYY/MM/DD/*/session.jsonl`
  (Muse Code), and `~/.local/share/opencode/opencode.db` (OpenCode)
- First run indexes all sessions; after that only the bytes a session has added are read, except for Grok, which rewrites its whole history file on every save, and OpenCode, whose sessions are database rows re-read whenever one changes
- The first run after a parser change, such as the one that added tool calls, reads every session still on disk once more, about a minute for the Air's history; a session whose transcript is gone keeps what was indexed before
- Omit the query to list recent sessions instead of searching
- On macOS the scripts run under Homebrew's `/opt/homebrew/bin/python3` (3.14 or newer) through their shebang. If it is missing, `brew install python` fixes it.
- Run tests with `PYTHONPATH=scripts /opt/homebrew/bin/python3 -m unittest discover tests -v` from the skill root
- User and assistant messages are indexed, and each tool call as a row of its own; tool results, thinking blocks, state snapshots, and synthetic harness context are skipped
- Results show a `[claude]`, `[codex]`, `[grok]`, `[antigravity]`, `[muse]`, or `[opencode]` tag to indicate the source, and an excerpt from a tool call starts with `[tool]`
- Muse Code indexing keeps prompts, committed assistant messages, and native tool-call inputs. Repeated context snapshots, output deltas, tool-result text, and failed-turn errors are not answers.
- An OpenCode session's `File:` is `<opencode.db>#<session id>`; pass it to `read_session.py` as-is
- A session marked `(transcript gone)` keeps its indexed messages, and indexing
  also saves them to `~/.local/share/recall/gone/<date>_<source>_<project>_<id>.md`,
  once, so they outlive the index; read that file instead of the transcript.
  `recall.py --forget SESSION_OR_FOLDER` removes both, for a throwaway session
  that was deleted on purpose or every one that ran in a folder. It leaves any
  session still on disk
- Antigravity records no working directory, so its sessions show no project and `--project` cannot narrow to them
