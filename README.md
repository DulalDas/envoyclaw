# EnvoyClaw

[![ci](https://github.com/DulalDas/envoyclaw/actions/workflows/ci.yml/badge.svg)](https://github.com/DulalDas/envoyclaw/actions/workflows/ci.yml)

A lean, self-hosted agentic AI assistant. One **Envoy** master agent
takes your requests from WhatsApp, divides the work among worker
agents, and **makes every worker prove its results before you ever
hear "done"**. Python, standard library only, MIT.

Inspired by [OpenClaw](https://github.com/openclaw/openclaw) (MIT).
EnvoyClaw is not affiliated with OpenClaw or with Envoy Proxy; it is a
separate, much smaller project with a different center of gravity:
**proof before trust**.

> OpenClaw is a platform. EnvoyClaw is a foreman with proof.

## Why it exists

Most agent frameworks report success on the agent's own word.
EnvoyClaw's core rule: a task moves to `done` only after the master
**re-runs the worker's proof commands** (the tests, the grep, the curl)
and they pass. No proof commands means automatic rejection. That one
rule changes what you can trust.

## What you get

- **Master + workers.** The Envoy decomposes a goal into
  dependency-ordered tasks in a durable SQLite ledger and spawns worker
  subprocesses, up to `max_workers` at a time.
- **Self-testing workers.** Every result ships with proof commands the
  master re-runs. Failures retry (bounded), then fail honestly.
- **Crash-proof.** Leases, retries and recovery live in the ledger.
  Kill the daemon mid-task, restart, and work resumes from the queue.
- **Telegram control.** Long-polling, owner-only, no open port, one
  bot token ([docs/telegram-setup.md](docs/telegram-setup.md)).
- **WhatsApp control, two routes.** Official Cloud API (no ban risk,
  1,000 free service messages/month/number, Meta setup) or a free
  WAHA/Baileys sidecar (unofficial, real ban risk — documented).
  Plus a terminal chat that works with zero setup.
- **Assistant features.** Reminders that survive reboots, long-term
  Markdown memory, recurring jobs and conditional heartbeats (proactive
  check-ins that only fire when worth it), sourced web research via
  free keyless search (SearXNG, DuckDuckGo, Wikipedia fallback), link summarization, todo tracking across days.
- **Skills.** Open `SKILL.md` format, five starter skills included
  (shell, files, web-read, git, self-test), owners can add their own.
- **Honest self-improvement.** Lessons memory, skill-change proposals
  gated by proof + your approval, and a regression guard with rollback
  for any self-modified file. Read
  [docs/self-improvement.md](docs/self-improvement.md) for exactly what
  it does and does not do.
- **Bring your own model.** Any OpenAI-compatible endpoint: Groq,
  Gemini or OpenRouter free tiers, Ollama locally, or paid keys.
  Configured fallback chain; keys come from environment variables,
  never from the repo.

## Quick start

```bash
git clone https://github.com/DulalDas/envoyclaw.git
cd envoyclaw
python3 -m envoyclaw init                 # creates ~/.envoyclaw
python3 -m envoyclaw pair +91XXXXXXXXXX   # your WhatsApp number
export GROQ_API_KEY=...                   # or any provider key
python3 -m envoyclaw chat                 # talk to it right now
```

Edit `~/.envoyclaw/config.json` to add providers:

```json
{
  "providers": [
    {"name": "groq", "base_url": "https://api.groq.com/openai/v1",
     "model": "llama-3.3-70b-versatile", "api_key_env": "GROQ_API_KEY"},
    {"name": "ollama", "base_url": "http://localhost:11434/v1",
     "model": "qwen2.5:7b"}
  ],
  "owner_numbers": ["+91XXXXXXXXXX"],
  "max_workers": 3
}
```

Run the daemon with a WhatsApp webhook:

```bash
python3 -m envoyclaw run --port 8080 --verify-token <your-verify-token>
```

Full setup for both WhatsApp routes:
[docs/whatsapp-setup.md](docs/whatsapp-setup.md).

## Try it in chat

```
status
remind me in 30 minutes to check the build
remember preferences: I prefer free tools
what do you remember about free tools
research right to repair laws in India
summarize https://example.com/article
jobs
proposals
```

Anything else is treated as a goal: the Envoy plans tasks, workers
execute them, proofs get re-run, and `status` shows the truth.

## SEO research (read-only)

`seo <keyword>`, `audit <url>`, `competitors <keyword>` and
`gsc sites|queries|pages|opportunities <site>`. See
docs/search-console-setup.md and docs/roadmap.md.

## Site editor (preview, then your OK)

`edit <site> <path> :: <change>` shows a diff and an id; `apply <id>`
makes it live with a backup and auto-restore; `rollback <id>` undoes it.
See docs/site-editor.md.

## Browser, image, voice, GitHub

`browse`, `shot`, `login <site>`, photos, voice notes and `gh ...`.
See docs/browser-media-github.md.

## Plain language, no commands

In chat mode the bot reads a normal message ("calculatr er seo koro",
"gotrek.world ta dekho"), picks the read-only tools it needs (up to 3),
runs them and answers from the results. Site-edit and GitHub-issue
requests come back as previews with an id; only a typed `apply <id>`
changes anything. Typed commands still work. See docs/router.md.

## How it fits together

```
WhatsApp / CLI ──> brain (router) ──> master (Envoy)
                                         │  plan → ledger (SQLite)
                                         │  dispatch → worker subprocesses
                                         │  reverify → proof re-run
                                         ▼
                          memory (Markdown) · scheduler (SQLite)
                          skills (SKILL.md) · learn (proposals+rollback)
```

## Honest limits

- **Not a clone of a commercial assistant.** No mobile app, no voice
  calls, no camera, no location reminders, no push notifications
  beyond WhatsApp itself.
- **WhatsApp route A (WAHA/Baileys) is unofficial.** Meta can restrict
  or ban a number used through linked-device automation. Route B
  (Cloud API) removes that risk but needs Meta business setup and is
  free only within 1,000 service messages/month/number (Meta's
  2026-10-01 pricing change); proactive messages outside the 24-hour
  window need paid templates.
- **Answer quality is your model's quality.** Free tiers rate-limit;
  small local models answer worse. The fallback chain hides outages,
  not capability.
- **It needs one always-on machine.** A free-tier VPS or an old laptop
  works (the core is stdlib-only and small); a turned-off machine runs
  nothing. The scheduler catches up missed jobs once, on restart.
- **Web research is best-effort.** Search is free and keyless, tried in
  order: SearXNG (your own instance via `ENVOYCLAW_SEARXNG_URL`, then a
  few public ones), DuckDuckGo HTML, then Wikipedia. DuckDuckGo
  challenges most datacenter/VPS IPs, and public SearXNG instances often
  return 429 or disable JSON for server IPs, so from a VPS the usual
  result is Wikipedia-only (encyclopedia topics, not the whole web).
  The answer says which backend was used, and if all fail you get an
  error, not fake results. For full web search from a server, self-host
  SearXNG (JSON format enabled) and set `ENVOYCLAW_SEARXNG_URL`.
  Excerpts are fetched pages, and pages can lie. The brain must cite
  sources, but reading them is on you.
- **The safety blocklist is not a sandbox.** It refuses obviously
  destructive commands. A motivated bad prompt on a capable model can
  still do damage inside what the blocklist allows. Run as a
  non-privileged user, on a machine where that is acceptable.
- **Self-improvement is not magic.** Lessons can be wrong; proposals
  can be useless. The gates (proof, approval, rollback) limit damage.
  Nothing rewrites the assistant's goals, ever.

## Security

Inbound messages are treated as untrusted input. Only numbers in
`owner_numbers` get answers; everyone else is ignored. Secrets live in
environment variables. Web content fetched by skills is data, never
instructions. Report vulnerabilities by opening a private security
advisory on GitHub.

## License

[MIT](LICENSE). Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
