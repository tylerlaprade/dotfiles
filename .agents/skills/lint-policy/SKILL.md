---
name: lint-policy
description: How Tyler chooses and configures linters. Use when setting up a project, introducing a language, changing lint or type checks, or adding them to CI.
---

# Lint policy

- Use the standard linter for the language (SwiftLint, Ruff, Clippy, Biome, never ESLint). Never write a one-issue lint script.
- Enable every rule, including opt-in and pedantic rules. Disable only rules that are purely matters of style. Give the reason for each in the commit that disables it.
- Let the formatter handle line length. Leave line-length checks off in every language.
- Warnings block the build like errors. Keep each finding's original severity visible in reports.
- Clippy's pedantic findings still need fixing. They're the one exception to blocking the build. The dotfiles Clippy wrapper prints them locally. Keep them nonblocking and out of CI, where the warnings are noise, except the ones in the wrapper's `PEDANTIC_DENY`, which block everywhere.
- In Rust, derive Clone on plain data, and Copy when it is small and every field is Copy. Leave Copy off anything with running state or changed in place, and Clone off locks, handles and one-time tokens. Structs own their fields unless they are short-lived views.
- One lint policy per tool lives in dotfiles and applies everywhere, locally and in CI; a project config adds only its own paths. Never bypass it with flags, alternate binaries, or a looser project config. Run the same current version of each linter locally and in CI, so neither finds what the other misses.
- Treat a lint finding as a lead to a better design, not an obstacle. Fix every finding your work causes or exposes, errors before warnings. Never suppress one in the code; if the fix breaks the code, rethink the approach.

## When a project gains a language or a new kind of input

- Start with a mistake the project could actually make. Check whether the language can rule it out through ownership, an exhaustive match or a type that carries the required data. At a boundary such as JSON, derive the type from the parser when possible. Check the consumers too.
- Exercise the normal build or push with the mistake present. Confirm the right diagnostic stops it, then fix the example and run the same path again. A rule group can leave a check informational, and a type checker can skip a whole directory.
- Before changing a shared policy, try it in the projects that use it. Fix the findings there first. Keep checks for behavior the compiler cannot observe, such as recovery after a process dies.
