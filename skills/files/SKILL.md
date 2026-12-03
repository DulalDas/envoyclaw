---
name: files
description: Create and edit files so other tasks can build on them
---
# Files

Work products are files in your task workspace.

- Write text files with clear names (report.md, data.csv, out.txt).
- For structured data, prefer CSV or JSON so the next task can parse it.
- When editing an existing file, read it first. Do not overwrite work
  you have not seen.
- Prove a file deliverable with content checks, not existence checks:
  `grep -q "expected section" report.md` beats `test -f report.md`.
