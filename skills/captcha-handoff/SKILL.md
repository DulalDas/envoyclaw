---
name: captcha-handoff
description: When a web flow hits a captcha, pause, show it to the owner, and click what they say. Never solve it automatically.
---
# Captcha handoff

The owner solves the captcha. The agent is only the hand.

- Never try to solve, bypass or outsource a captcha. Do not use solver
  services, audio tricks or model vision on the challenge.
- reCAPTCHA v2 (checkbox + image grid): the flow clicks the checkbox,
  screenshots the challenge frame and sends it to the owner with the
  prompt. The owner replies with tile numbers counted row by row from 1
  at the top left ("2 5 6"; "4x4: 1 6 11" for a 4x4 grid). The agent
  clicks those tiles and presses Verify, then repeats for the next
  round. "reload" asks for a new challenge, "skip" gives up.
- Simple image or text captcha: configure `captcha_image_selector` and
  `captcha_input_selector` for the site; the owner replies with the text.
- Invisible reCAPTCHA v3 and hCaptcha cannot be handed off. Say so and
  treat that site as out of reach; do not retry in a loop.
- Honest limits: the owner must answer within 10 minutes or the flow
  stops cleanly (nothing submitted). A site may still reject a session it
  scores as automated even after a correct answer. Tile geometry follows
  Google's public widget layout; override `captcha_geometry` in the site
  config if it changes.
- Nothing about the owner's answer is stored beyond the run.
