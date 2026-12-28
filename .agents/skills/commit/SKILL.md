---
name: commit
description: Commit the current changes, each piece of work in its own commit. Triggers on /commit.
disable-model-invocation: true
---

# Commit each piece of work on its own

Keep each piece of work in its own commit. Start with what you wrote this session.
Check every hunk of `git diff` against your edits, including changes already there
when you first read the file. Keep other sessions' lines out of the commit for your
work.

For a mixed file, save `git diff --no-ext-diff HEAD -- <file>` to a patch file. Keep
just your hunks in it. Run `commit-own --patch <patch-file>` to keep other sessions'
staged work out of your commit.

Take responsibility for what's left, as the shared rules say. Leave edits a running
session is still making with that session. When a session has left work behind,
commit the good work separately and delete the trash.

Verify each committed diff and the final working tree status.
