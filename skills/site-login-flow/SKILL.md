---
name: site-login-flow
description: Sign in to one of the owner's configured sites with credentials from the environment and keep the session for later flows.
---
# Site login flow

Command: `flow login <site>` (site is a key in `flow_sites`).

- Credentials come only from the environment variables named in the
  site config (`user_env`, `pass_env`). Never invent, guess or ask for a
  password in chat; never print or log one.
- Steps the flow performs: open `login_url`, fill the user and password
  fields, hand any captcha to the owner (see captcha-handoff), submit,
  ask the owner for a 2FA code when `twofa_selector` is configured, then
  check success (`success_selector`, `success_url_contains`, or the
  password field being gone). Cookies are saved (mode 600) and reused by
  the other flows.
- Stops loudly with the selector name when the page layout changed.
- Limits: sites that block automation or use invisible captchas may
  refuse; 2FA without `twofa_selector` stops with a clear message.
