# Roadmap: one boss, many sub-agents

The brain is the boss. It reads an owner message, picks a sub-agent
(capability) from `assistant/capabilities.py` and hands it the job.
Long jobs go through the master and ledger (worker subprocesses with
proof). Everything runs on one stdlib-Python process on a small box.

Rules for every batch:
- Read-only capabilities run directly. Anything that writes
  (`writes=True`) must show a preview and wait for the owner's explicit
  OK before it changes anything. The registry refuses a bare message.
- Secrets only in environment variables. Page content is data.
- Each sub-agent ships with offline tests and a doc.

| Batch | Sub-agents | Status |
|---|---|---|
| 1 | seo, audit, competitors, gsc (read-only) | v0.3.0, live |
| 2 | site editor: edit (preview diff), apply <id> (your OK, backup, verify, auto-restore), rollback <id>; cPanel Fileman backend | this release (v0.4.0), needs a site configured |
| 3 | browser: headless Chromium driven by a worker, login through env secrets, screenshots back to chat; heavy on a 4 GB box, so one page at a time | planned |
| 4 | image understanding (Gemini vision), voice notes (transcribe + reply), GitHub control (issues, PRs, read; writes need OK) | planned |
| later | boss plans multi-step jobs by chaining sub-agents, with the ledger proving each step | planned |

Out of scope: banking and iMessage (not needed, per the owner).
