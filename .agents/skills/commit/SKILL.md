---
name: commit
description: Commit the current changes, each piece of work in its own commit. Triggers on /commit.
disable-model-invocation: true
---

# Commit each piece of work on its own

Commit what you wrote in this session, and check every hunk of `git diff`
against your own edits. A line you did not write never goes into your commit,
even if it was already in the file when you first read it. When a file holds
both, stage just your hunks, for example by applying a patch of them with
`git apply --cached`. When another session has staged its own work, use
`commit-own`, as the shared rules say.

Then settle any leftover work in the tree, as the shared rules say: commit
what is good as its own commit, delete what is trash, and leave alone what a
running session is still editing. Afterward, verify each committed diff and
the final working tree status.
