---
name: account-profile-setup
description: Set up or update a profile (bio, links, display name) on a platform after login.
---
# Account profile setup

Command: `flow run <site> profile [:: bio=... | website=...]`.

- A profile is a form flow (`type: profile`) behind login. Fields take
  values from the owner's text or config, never invented ones.
- Avatar upload is not supported (the browser never uploads files);
  tell the owner to add it by hand.
- Approval screenshot before saving, same as every submit.
- Limits: platforms with strong bot protection may refuse; do not
  retry in a loop.
