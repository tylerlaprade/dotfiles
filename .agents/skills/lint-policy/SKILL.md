---
name: lint-policy
description: How Tyler chooses and configures linters. Use before adding a linter to a project, changing which rules one enables or their severity, or running one in CI.
---

# Lint policy

- Linters: use the standard tool for the language (SwiftLint, Ruff, Clippy, Biome; never ESLint), never a bespoke one-issue script. Enable every rule, opt-in and pedantic included, then disable only rules that are pure style opinion, each with its reason in the commit that disables it. Line length is the formatter's job, so line-length rules stay off in every language. Warnings are errors and block the build, with one exception: Clippy's pedantic group is advice to fix, so it prints locally, never blocks, and stays out of CI, where nobody reads warnings. The dotfiles Clippy wrapper does this; never make pedantic blocking or add it to CI. Keep each finding's original severity visible in reports.
- One lint policy per tool lives in dotfiles and applies everywhere, locally and in CI; a project config adds only its own paths. Never bypass it with flags, alternate binaries, or a looser project config. Run the same current version of each linter locally and in CI, so neither finds what the other misses.
- Treat a lint finding as a lead to a better design, not an obstacle. Fix every finding your work causes or exposes, errors before warnings. Never suppress one in the code; if the fix breaks the code, rethink the approach.
