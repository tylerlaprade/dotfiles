# Changelog

Forked from [arjunkmrm/recall](https://github.com/arjunkmrm/recall) at 0.2.2 on
2026-03-03. Upstream is at 0.4.1 and has moved in a different direction: its
third source is `pi` where ours is Grok, so the two cannot simply be merged.
Versions below 0.2.3 are upstream's; from 0.2.3 on they are local.

## 0.16.0 — 2026-12-31

- `--forget SESSION_OR_FOLDER` removes a deleted session from the index and from
  `~/.local/share/recall/gone/`, by its id or by the folder it ran in, with
  `--source` and `--project` to narrow it. Before, a throwaway session deleted
  on purpose stayed searchable, made-up lines included. A session whose
  transcript is still on disk is kept.

## 0.15.0 — 2026-12-18

- Each Mac keeps a copy of every other Rex host's session transcripts in
  `~/.local/state/recall/hosts/<host>/`, and a plain search covers the copies
  whether or not that Mac is awake. `scripts/mirror.py` asks a reachable host
  for its session files with their sizes and mtimes, copies the ones whose size
  or mtime differ from the last run's record, and never changes or deletes an
  original. A session deleted at its source stays in the copy. The
  `com.tylerlaprade.recall-mirror` launch agent runs it at login and every 30
  minutes, which launchd also catches up after sleep. A result from a copy shows
  `[claude on air]` and its `File:` path opens with `read_session.py`.
- A transcript that grew is not copied whole again: mirror.py appends only the
  bytes past the copy's end, after the source's first bytes hash the same as the
  copy. A file whose start changed, as Grok's rewrites and OpenCode's database
  do, is copied whole. A run that has files to copy prints their count and size
  first.
- Only the always-on Mac (the `agent` role in `scripts/setup/machines.conf`)
  mirrors. Any other Mac copies nothing, because its disk is small, and its
  plain search also searches the always-on Mac live through Rex, as `--host`
  does. When that Mac cannot be reached, stderr says its sessions are missing
  and the exit code is 4.

## 0.12.0 — 2026-12-05

- Codex rollouts it has compressed in place, `rollout-<ts>-<uuid>.jsonl.zst`,
  are indexed and read, through Python's own zstd. Codex 0.174 compresses a
  rollout it is done with, so each one looked gone, and one compressed before
  it was ever indexed was never found. A compressed rollout is read whole, not
  resumed, and one indexed before it was compressed keeps its messages, which
  move to the compressed file.

## 0.11.1 — 2026-12-04

- A session read again no longer scans the whole index to drop its old rows.
  FTS5 cannot index a column it does not search, so every re-read session cost
  a full scan, and the full reindex that 0.11.0's parser change needed took 2
  hours 19 minutes on the 8 GB Air while it was heavily loaded. An ordinary
  index on the session column of the FTS5 content table now finds a session's
  rows directly: timed side by side on a copy of that index, one session's
  delete fell from 1.6–4.6 seconds to under 3 milliseconds, and a full reindex
  afterward took 55 seconds. Saving gone sessions reads each one's rows through
  it too.
- The dotfiles Tests workflow runs this suite, Ruff and Pyrefly on every push
  that touches the skill.

## 0.11.0 — 2026-12-04

- Every tool call is indexed as a row of its own, so a search can find which
  session ran a command, edited a file, messaged someone, or called a tool.
  The row holds the tool's name and a short form of its input, capped at
  1,000 characters: a command, a file path, a message with its recipient and
  summary, an agent's type, description and the start of its prompt, a
  skill's name and args, the questions asked, or for any other tool its input
  as JSON. Each source's own call shape is read: Claude's `tool_use` blocks,
  Codex's calls and the commands, MCP calls and file changes a code-mode
  script ran, Grok's `tool_calls` and backend searches, Antigravity's planner
  calls, and OpenCode's tool parts.
- Tool results stay out. A call that was denied or failed gets one line in
  their place: `denied:` and Claude Code's denial kind, or `error`.
- An excerpt from a tool call starts with `[tool]`. Tool calls are searched by
  default; `--no-tools` leaves them out and `--tools-only` searches nothing
  else. Both reach another Mac through `--host`.
- `read_session.py --tools` prints each tool call after the turn that made
  it, as the index holds it. Without the flag it prints what it always has.
- The parser version is now 3, so the next run reads every session still on
  disk once more to pick up its tool calls.

## 0.10.0 — 2026-12-04

- Each indexing pass saves what the index holds for every session whose
  transcript is gone, one Markdown file a session in
  `~/.local/share/recall/gone/`, named by date, source, project and session
  id, with the messages in order. Claude Code deleted transcripts older than
  30 days until mid-November, and the index was the only copy of those; now
  they outlive a rebuilt or lost index too. A file is written once and never
  touched again, and only its owner can read it.

## 0.9.0 — 2026-12-04

- `--host HOST` also searches another Mac, in its own index there, through a
  terminal block Rex opens on that Mac with no window and closes once read.
  The transcripts stay on their Mac. Each Mac's results come in their own
  section, and each header and source tag names the Mac, as in
  `[claude on Tylers-MacBook-Air]`. Repeat it for more hosts, or give `all`
  for every Rex host, each Mac once. A Mac that could not be searched is
  named on stderr and makes the exit 4, since the answer is then partial.
- `--json` prints this Mac's results as one line of JSON, the form `--host`
  reads back.

## 0.8.2 — 2026-12-02

- A search result whose transcript file has been deleted now shows
  `(transcript gone)` beside `File:`, and `read_session.py` says so on stderr
  and exits 5 instead of a bare 1. The index entry stays: it is the only
  record left of that session.

## 0.8.1 — 2026-10-02

- A message sent while Claude Code was still working is now indexed and
  printed. Claude Code stores it only as a queued-command attachment, never
  as a user turn, so search could not find it and `read_session.py` left it
  out. Rulings spoken between tool calls were missing from the voice sweep
  for that reason. Task notifications queued the same way stay out.
- The parser version is now 2, so the next run re-reads every Claude session
  once to pick up those messages.

## 0.8.0 — 2026-10-01

- Runs on Homebrew's Python instead of macOS's 3.9. Both scripts name
  `/opt/homebrew/bin/python3` in their shebang and are run directly, so a
  missing interpreter fails as a bad interpreter rather than falling back to
  an older Python. The code now needs 3.13 or newer.
- Session files are found with `Path.glob` instead of `glob.glob`. The set is
  the same: names starting with "." are still skipped unless the pattern
  spells them out, and symlinked directories are still followed. A test now
  holds both rules.

## 0.7.1 — 2026-09-30

- A transcript field holding the wrong kind of JSON no longer ends the run.
  A Codex `payload` or Grok `info` that was not an object, or a `text` that
  was not a string, raised past the parser, and since nothing is committed
  until every file is read, the whole pass was lost. Such a field now reads
  as empty, the way a corrupt line already cost only that line.
- `read_session.py` skips a line that is valid JSON but not an object, as the
  indexer does, instead of dying on it.
- Running `tests/test_incremental.py` directly ran 35 of its 54 tests: a
  `unittest.main()` in the middle of the file stopped the rest being defined.
- Typed throughout, so Ruff and basedpyright check it clean. Search and list
  queries are now fixed SQL with optional filters rather than strings built
  per call; results are unchanged.

## 0.7.0 — 2026-09-24

- A run that skips session files now says so: exit `4` means the results (or
  their absence) came from a partial index, replacing the `0` or `1` a whole
  index would have given. An agent must not conclude "nothing exists" from a
  4, the way it must not from a 3 — the trap the exit-3 change closed, one
  step further down.
- Skipped files are reported once per run instead of one warning line each:
  up to ten are named with their reason on stderr, then a count of the rest.
  A directory of unreadable files no longer buries the terminal, and the
  names are what diagnose it.

## 0.6.0 — 2026-09-15

- Exit codes now distinguish "no results" from "the index is broken": `0`
  means results, `1` means nothing matched, `3` means the index could not be
  opened or migrated. A broken index used to exit 0 with an empty result, so
  every caller concluded nothing about the query exists — the one wrong
  conclusion an agent is most likely to act on.
- Audited the never-prune rule while here: the parse-then-replace ordering
  from 0.3.1 already means a file that cannot be read keeps whatever the
  index holds, and the suite's unreadable-file tests pin it. Nothing in the
  code had to change for that half.

## 0.5.0 — 2026-08-28

- Index Antigravity (`agy`) and OpenCode sessions, so a ruling or decision made
  in either is searchable beside the Claude, Codex, and Grok ones.
- Antigravity keeps an append-only transcript per trajectory, a subagent's
  sitting beside its parent's, and resumes from a byte offset like Claude and
  Codex. Only the typed request and the planner's reply are kept; the tool
  steps that make up most of a trajectory are dropped, as they are everywhere
  else. It records no working directory, so those sessions carry no project.
- OpenCode keeps every session as rows in one SQLite database, so a session is
  addressed as `<opencode.db>#<session id>` and re-read whenever its own
  `time_updated` moves — one changed session does not cost a re-read of the
  rest. A message's text is joined from its `part` rows; reasoning parts are
  dropped.
- `scan_session_files` now yields a third value, the stored time for a source
  whose sessions are rows rather than files. Real files still get stat'd.
- `pointed_at` swaps the two new locations as well. Without that the suite
  would have indexed the real `~/.gemini` and `~/.local/share/opencode` — it
  did, until the fixtures caught it.

## 0.4.0 — 2026-07-27

- Take list mode from upstream 0.4.1. Run `/recall` with no query and it lists
  recent sessions by date rather than demanding a keyword — the answer to
  "what was I working on" rather than "where did I say X". `--project`,
  `--days`, `--source` and `--limit` all still apply, and it never touches the
  full-text index.
- Cover the parts of the tool the suite had never reached: `migrate_db_location`,
  the Grok `summary.json` fields, and Claude and Grok transcripts made mostly of
  the non-conversational entries real ones are full of. The fixtures now carry
  text where the parsers look for it — without that the entry-type filter was
  never actually exercised, and removing it failed nothing.
- Stamp `parser_version` with the literal 1 on upgrade rather than whatever
  the current version happens to be, which would have certified legacy rows as
  parsed by a parser they never saw.
- Drop `NEAR` from the operator list. A real one is written `NEAR(a b)`, which
  splits on the space before it reaches the query sanitizer, so listing it only
  looked like support.

## 0.3.3 — 2026-07-27

Found by a fresh adversarial pass over the rewritten code. The first of these
was a day old.

- Rebuilding the message index is one transaction now. `executescript` commits
  each statement as it runs, so a run killed during the 12-second rebuild left
  a half-built table behind, and every run after that died on "table
  messages_rebuilt already exists" with no way out but hand-editing SQLite.
- Creating and migrating the schema now happen only with the lock held. They
  are writes, and a run that gave up waiting was doing them anyway — crashing
  where the timeout exists to fall back to searching.
- `--reindex` no longer deletes a session before re-reading it. It deleted
  every row whose file existed, then spent 35 seconds reading them; anything
  that stopped being readable in between was simply gone. Each file is now
  replaced only once it has been read, which is what the incremental path
  already did.
- Claiming a session id no longer deletes the session that held it. Two
  workflow journals derive the same id, and when the holder's file aged out
  the other inherited the id by deleting its messages — destroying a session
  that existed nowhere else. Only a file the index has never seen can inherit
  an id, which is the case that actually means the session moved.
- An upgrade from before `file_path` was stored duplicated every message,
  because the migration gives every existing row an empty path and they all
  collapse onto one key. 42 sessions in this index held every message three
  times as a result; they have been deduplicated.
- A line of valid JSON that is not an object — `[1,2,3]`, `42`, `null` — ended
  the whole run rather than being skipped like any other unusable line. Same
  for a Grok `summary.json` that is not an object.

## 0.3.2 — 2026-07-27

Two of these had been wrong since before the fork, and both were found by
measuring search results rather than reading the code.

- The recency bias ran backwards. bm25 scores are negative and results sort
  ascending, so multiplying by `(1 - 0.2 * boost)` moved recent sessions
  *later*. The feature added to surface recent work was burying it: across 15
  real queries it made the top ten older in ten of them and newer in none, and
  in two it pushed the single best match off the first page entirely.
- Roles were searchable. `role` held the literal words "user" and "assistant"
  and was an indexed column, so searching either matched 87% of every message
  in the index — 172,673 rows of 197,795, of which only 5,038 actually said
  the word. Any query containing "user" was silently narrowed to user turns.
  The index is rebuilt in place from the rows it already holds, since many
  indexed sessions no longer have a file to re-read.
- Fetch excerpts only for results that are shown. Search over-fetches three
  times the requested rows so re-ranking has room, then discarded two thirds
  of the excerpts it had just built, one FTS5 query each. `the` went from
  5.41s to 1.36s and `code` from 1.01s to 0.48s.
- `read_session.py` hid messages the index holds. It applied every skip marker
  to every format while the indexer applies each source's markers only to that
  source, so a Claude turn carrying a `<system-reminder>` was searchable but
  refused to print. It now shares the marker sets and `extract_text` with
  `recall.py` rather than keeping a copy that had drifted.
- The test suite indexed the real home. The concurrency test entered the
  fixture's global-swapping context manager inside each thread, so one thread
  restored the real session directories while the other was still scanning —
  3877 real files read on every run, and 33s instead of 2.2s.

## 0.3.1 — 2026-07-27

Everything here was found by testing the 0.3.0 work rather than reading it.

- Stop `--reindex` from destroying sessions whose files are gone. It emptied
  both tables and rebuilt from disk, so on this machine a rebuild silently
  dropped 2960 of 6908 sessions — nearly half, and the index is the only place
  they still exist. It now re-reads what it can and leaves the rest alone.
- Keep the `--reindex` deletes inside the run's transaction. They were
  committed before the rebuild started, so every concurrent search saw an empty
  index for the length of the rebuild, and a run killed part way through left
  it empty for good.
- Stop a read error from pruning a session. The old rows were deleted before
  the file was parsed, so a permission error, or a transcript rotated away
  between the scan and the read, silently dropped what was already indexed.
- Make `PARSER_VERSION` do its job. The mtime check returned before anything
  looked at it, so a bump reached only sessions that were still growing —
  99.7% of them would have kept their old parsing for good.
- Quote any search term FTS5 would read as syntax, not just hyphenated ones.
  `recall.py`, `CI/CD`, `v1.2.3` and `don't` each failed outright with a
  syntax error and reported no matches.
- Survive a timestamp that is a number but not a finite one. It raised out of
  the parser, past the commit, and discarded the whole run's work.
- Refuse `--limit 0` and below. SQLite read it as no limit and the results were
  then sliced from the wrong end.
- Drop the lock-file mtime signal. It let a run skip indexing when another had
  finished a scan that started before the file it needed appeared. Re-reading
  the sessions table after taking the lock answers the same question honestly,
  and takes the mechanism out of the code.

## 0.3.0 — 2026-07-25

- Index only the bytes added since the last run, rather than deleting and
  re-parsing every session file that changed. Indexing ~150 live transcripts
  went from 42s to under a second. Sessions carry a `byte_offset`, a hash of
  the 4 KB before it, and a `parser_version`; if any of the three fails to
  line up, that file is read in full as before. Existing databases upgrade in
  place — each session is read once more and picks up an offset from then on.
- Never resume into a Grok `chat_history.jsonl`. Grok rewrites the whole file
  through a temp file on every save, so a byte offset into it means nothing.
- Give each file its own session id. Every workflow `journal.jsonl` derived the
  same id from its filename, so 142 files shared one row.
- Serialize indexing across concurrent sessions with a lock at
  `~/.recall.db.lock`. After 20 seconds a run stops waiting, says so, and
  searches the index as it stands rather than hanging.
- Run FTS5 `optimize` only on `--reindex`. It rewrites the whole index, which
  cost seconds on every run and bought nothing incrementally.
- Count the index only when there is a header to print. Counting an FTS5 table
  walks all of it, and a search with no matches never prints the count.
- Give sessions with no title of their own one at the point they are shown,
  rather than storing it. A stored fallback could not be told apart from a real
  title, so a title Claude wrote after the first index was never picked up.
- Stop a renamed session file from being indexed twice. Its messages were left
  under the old row while the new path inserted its own copy, and every further
  rename doubled it again.
- Add a test suite, run with `python3 -m unittest discover tests -v`. Fixtures
  are synthetic, so it never reads real sessions or the real index.

### Taken from upstream

- Sanitize hyphens for FTS5, which reads a bare `-` as NOT. Searching
  `claude-code` failed outright with `no such column: code`.
- Create the index 0600. It holds the text of every conversation. Unlike
  upstream this also fixes the mode on an existing database.

### Still not taken from upstream

- CJK search (0.3.0), and `pi` sessions and list mode (0.4.0, 0.4.1).

## 0.2.2

- Add slight recency bias to search ranking
- Blend BM25 relevance with time-decay boost (half-life: 30 days, 20% weight)
- Over-fetch 3x candidates before re-ranking to avoid cutting off recent results

## 0.2.1

- Batch message inserts with `executemany`
- Disable FTS5 automerge during bulk insert, optimize after
- Add MIT license

### Reindex benchmarks (1939 sessions, ~50K messages)

| Version | Time |
|---|---|
| 0.2.0 | ~10.4s |
| 0.2.1 | ~7.4s |

## 0.2.0

- Add Codex session support — indexes both `~/.claude/projects/` and `~/.codex/sessions/`
- Unified search across Claude Code and Codex sessions
- Results tagged with `[claude]` or `[codex]` to show origin
- New `--source claude|codex` flag to filter by tool
- DB moved from `~/.claude/recall.db` to `~/.recall.db` (auto-migrated on first run)
- Schema migration adds `source` and `file_path` columns to existing databases
- Results now show full `File:` path — works with subagent sessions nested in subdirectories
- New `read_session.py` script for reading transcripts (auto-detects format, JSON by default, `--pretty` for human-readable)
- Concise `extract_text` using list comprehension and `TEXT_BLOCK_TYPES` set

### Backward compatibility

- DB auto-migrated from `~/.claude/recall.db` to `~/.recall.db` on first run
- `source` column defaults to `"claude"` for existing rows
- If results are missing `File:` paths, run `--reindex` to backfill

## 0.1.0

- Initial release
- FTS5 full-text search over Claude Code sessions
- BM25 ranking with snippet extraction
- Incremental indexing via file mtime tracking
- `--project`, `--days`, `--limit`, `--reindex` filters
