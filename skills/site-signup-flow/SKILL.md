---
name: site-signup-flow
description: Fill and submit a signup form on a configured site, after the owner approves the filled page.
---
# Site signup flow

Command: `flow run <site> signup [:: key=value | key=value]`.

- Define the form under `flow_sites.<site>.flows.signup` with `fields`
  (selector plus `value`, `env` or `arg`) and `submit_selector`.
- Values come only from the config, environment variables or the
  owner's command. A field with no value stops the flow; never invent an
  email, name, password or birthday.
- The flow fills the form, screenshots it, and asks the owner "yes"
  before submitting. Captchas go to the owner (captcha-handoff).
- Email verification is not automated: after submit, tell the owner to
  open the verification email, or send the code to the agent when the
  site's verify flow is configured.
- Limits: sites that block automation may refuse; terms-of-service
  checkboxes are only ticked when the config names them explicitly.
