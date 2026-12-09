---
name: code-review
description: Review a diff or file for bugs, security issues and maintainability, with concrete patches.
---
# Code review

- Read the whole change and its tests before commenting. Run the tests
  and a linter if available; report real output, not guesses.
- Look for, in order: correctness bugs (off-by-one, None handling,
  concurrency, error paths), security (injection, secrets in code,
  unsafe deserialization, path traversal, missing auth), data loss,
  performance traps (N+1, unbounded loops), then readability and tests.
- Each finding: `severity | file:line | what is wrong | why it matters |
  suggested patch`. Show the patch as a minimal diff.
- Separate must-fix from nice-to-have. Say what is good in one line.
- Do not rewrite the author's style or demand unrelated refactors.
- Prove a claim by reproducing it: a failing test or command output
  beats an opinion.
