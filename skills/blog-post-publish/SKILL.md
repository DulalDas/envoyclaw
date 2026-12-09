---
name: blog-post-publish
description: Log in, create a post, preview it for the owner, publish it and return the live URL.
---
# Blog post publish

Command: `flow run <site> post :: title=... | body=...`.

- Spec under `flows.post` with title/body (and optional tags) fields. Use
  `kind: contenteditable` for rich editors, `result_selector` for the
  permalink.
- The flow reuses the saved session or logs in, opens the editor, fills
  the fields at human pace, screenshots the preview and waits for the
  owner's "yes" before clicking publish. Then it returns the live URL.
- Draft the post with the long-form-writing skill first when the owner
  gave only a topic; show the text before the flow runs.
- Separate fields with ` | ` (or new lines). A body with " | " in it
  should go on its own line.
- Limits: each site's editor differs, so selectors must be configured;
  block editors (Gutenberg, Medium) may need a simpler path such as the
  site's API. A changed layout stops the flow and names the selector.
