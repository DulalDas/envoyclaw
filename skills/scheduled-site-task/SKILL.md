---
name: scheduled-site-task
description: Run a configured site flow on a schedule (daily check, weekly post) and report the result.
---
# Scheduled site task

Command: `flow schedule daily 09:00 :: run <site> <flow>` or
`flow schedule cron m h dom mon dow :: run <site> <flow>`.

- Uses the normal scheduler (`jobs`, `cancel job <id>`). The result,
  or the failure, is sent to the owner each time.
- A flow that needs approval (post, signup, form) asks the owner each
  time. For an unattended run the owner sets `"confirm": false` on that
  flow in config on purpose; do it only for harmless flows such as read
  checks.
- Read-type flows (`type: read`, a selector to report) are the safe fit:
  a daily "check stats" or "check the site is logged in".
- Fails loudly: when a site layout changes the owner gets a message that
  names the selector, instead of silence.
- Limits: the machine must be on; one flow per site runs at a time.
