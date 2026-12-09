# Browser, image, voice, GitHub

## Browser (needs Chrome or Chromium on the machine)

- `browse <url>` renders a public page (JavaScript runs) and returns its
  text. `shot <url>` sends a screenshot back as a photo.
- `login <site>` signs in to a site you list in config.json
  `browser_sites`, then `browse <site> [path]` and `shot <site> [path]`
  read pages as the logged-in user. Nothing else is clicked or submitted.
  Credentials come only from the environment variables you name.

```json
"browser_sites": {
  "demo": {"base_url": "https://example.com",
           "login_url": "https://example.com/login",
           "user_env": "ENVOYCLAW_DEMO_USER",
           "pass_env": "ENVOYCLAW_DEMO_PASS",
           "success_url_contains": "/dashboard"}
}
```

Optional `"browser": {"binary": "/usr/bin/chromium", "no_sandbox": true}`.
`no_sandbox` is needed on some servers; use it only for pages you trust.
Public URLs only: private, loopback and link-local addresses are refused.
Sessions with a 2FA or captcha step will report "did not succeed".
The saved session cookies sit in `<home>/browser/cookies-<site>.json`
(mode 600). Headless Chrome needs roughly 300 to 600 MB while it runs,
one page at a time.

## Image and voice (Telegram)

Send a photo (the caption is your question) and the model describes it.
Send a voice note and it is transcribed (Gemini) and answered like text.
`apply` and `rollback` are never accepted from a voice note. There are
no voice replies. Limit 8 MB per file.

## GitHub

`gh repos`, `gh issues <repo>`, `gh prs <repo>`, `gh ci <repo>`.
`gh issue <repo> :: <title> | <body>` shows a preview; `apply <id>`
creates the issue. Set `ENVOYCLAW_GITHUB_TOKEN` to a fine-grained token
limited to the repos you want (read, plus Issues write if you want
issue creation). It never pushes code.

## GitHub writes (batch 6)

`gh commit <repo[@branch]> <path> :: <change>`, `gh revert <repo> <sha>`
and `gh deploy <repo> [workflow] [branch]` only ever stage a PREVIEW with a
change id (public repos are flagged). Nothing runs until he types
`apply <id>`; `rollback <id>` undoes a commit or revert. Writes need a
fine-grained `ENVOYCLAW_GITHUB_TOKEN` with Contents and Actions write.
Workflow files and non-text paths cannot be edited from chat. Plain
language reaches these through the router; approvals are never routed from
language and are refused on voice.

## Study mode (batch 7)

`study add <topic> [every N days]` (or "study koro: <topic>") makes EnvoyClaw
read docs and blogs on a topic and keep short notes in `knowledge/<topic>.md`;
later answers use matching notes, labelled as untrusted reference with the
source URL. Defaults: weekly (min 24h, max 30 days), 3 pages per run, one
fetch per site, 5 s gap, 30 fetches a day, robots.txt obeyed, ETag skip,
failures back off and pause after 5. `study list|show|now|url|remove`.
Config `study.notify` (default true) controls the one-line digest.
