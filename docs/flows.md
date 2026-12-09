# Browser flows

`flow list | login <site> | run <site> <flow> [:: k=v | k=v] | schedule ...`

Sites and flows are declared in `config.json` under `flow_sites` (see the
docstring in `envoyclaw/assistant/flows.py` for a full example). Secrets
are read from the environment variables the config names.

## Human-like browsing (defaults for flows)
- Real windowed Chrome when a display exists, or under `xvfb-run` when it
  is installed (`apt install xvfb`); otherwise headless. `"headed": false`
  forces headless.
- Persistent profile per site (`"persistent_profile": true` default).
- Normal user agent (no "HeadlessChrome"), `accept_language`, optional
  `timezone`, `window_size`.
- Typing in small bursts with random gaps, mouse glides to the element
  before clicking (`"human": false` turns it off).
These are plain settings, not stealth patches. Sites with strong bot
protection can still refuse; that is why captchas go to the owner.

## Captcha handoff
See `skills/captcha-handoff/SKILL.md`. Never automatic.

## Skill library (25 skills)
Starter: shell, files, web-read, git, self-test. Browser: site-login-flow,
site-signup-flow, blog-post-publish, form-filling, account-profile-setup,
scheduled-site-task, captcha-handoff. Hosting: vps-administration (`vps`),
cpanel-administration (`cpanel`). General: deep-research, seo-audit,
long-form-writing, social-media-kit, code-review, translation,
data-analysis, email-drafting, meeting-notes, website-health-check
(`health <url>`), image-prompt-craft.

Hosting config: `vps_hosts` {name: {host, user, port, key_path}},
`cpanel_sites` {name: {host, user, port, token_env}}. Changes are
previewed and need `confirm <id>`; deletes need a backup in the last 24h.

## Monitoring and the morning briefing
`monitor status | check | briefing | add <url> | remove <url>` (or just
"sob site thik ache?", "morning briefing dao"). Config (all optional):
"monitor": {"sites": ["calculatr", "gotrek.world"], "interval_minutes": 10,
"briefing_time": "08:00", "tz_offset_minutes": 330, "enabled": true,
"briefing": true}. Without "sites" it watches his known sites. A failure
is re-checked 20s later before an alert; DOWN alerts once, reminds every
3h, then BACK UP; SSL under 14 days warns once a day. 401/403/429 are
treated as bot-blocking, not outages. Search Console numbers appear when
it is connected (docs/search-console-setup.md); visitor counts need an
analytics source and are reported as not connected.
