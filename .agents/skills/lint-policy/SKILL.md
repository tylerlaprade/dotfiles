---
name: lint-policy
description: How Tyler chooses and configures linters. Use before adding a linter to a project, changing which rules one enables or their severity, or running one in CI.
---

# Lint policy

- Use the standard linter for the language (SwiftLint, Ruff, Clippy, Biome, never ESLint). Never write a one-issue lint script.
- Enable every rule, including opt-in and pedantic rules. Disable only rules that are purely matters of style. Give the reason for each in the commit that disables it.
- Let the formatter handle line length. Leave line-length checks off in every language.
- Warnings block the build like errors. Keep each finding's original severity visible in reports.
- Clippy's pedantic findings still need fixing. They're the one exception to blocking the build. The dotfiles Clippy wrapper prints them locally. Keep them nonblocking and out of CI, where the warnings are noise.
- One lint policy per tool lives in dotfiles and applies everywhere, locally and in CI; a project config adds only its own paths. Never bypass it with flags, alternate binaries, or a looser project config. Run the same current version of each linter locally and in CI, so neither finds what the other misses.
- Treat a lint finding as a lead to a better design, not an obstacle. Fix every finding your work causes or exposes, errors before warnings. Never suppress one in the code; if the fix breaks the code, rethink the approach.
