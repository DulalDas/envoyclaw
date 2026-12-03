---
name: shell
description: Run shell commands safely and check their results
---
# Shell

You may run shell commands inside your task workspace.

- Prefer small, single-purpose commands over long pipelines; a failed
  step in a pipeline hides which step failed.
- Stay inside the workspace directory. Never touch paths outside it.
- Every command is checked against a safety blocklist before it runs;
  destructive commands (disk wipes, fork bombs, piping remote scripts
  into a shell) are refused, not debated.
- Capture output that proves the step worked; you will cite it in your
  proof.
- If a command fails, read the error before retrying. Blind retries
  waste your attempt budget.
