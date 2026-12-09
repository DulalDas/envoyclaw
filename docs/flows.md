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
