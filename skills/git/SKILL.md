---
name: git
description: Version control work so nothing is lost
---
# Git

Use git inside the task workspace to track multi-step work.

- `git init` a fresh workspace before editing many files; commit after
  each working step with a message that says what changed and why.
- Never commit secrets: no API keys, tokens, or .env files. Check
  `git diff --cached` before committing when unsure.
- Never force-push or delete branches you did not create.
- Prove git work with `git log --oneline` and `git status` showing a
  clean tree.
