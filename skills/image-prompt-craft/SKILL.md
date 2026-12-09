---
name: image-prompt-craft
description: Turn a rough idea into strong image-generation prompts with style variants and a negative list.
---
# Image prompt craft

- Prompt shape: subject and action, setting, composition (shot type,
  angle), lighting, mood, style/medium, colour palette, quality and
  aspect ratio. One clear subject beats a crowded list.
- Be specific: "a ginger cat asleep on a sunlit windowsill, low angle,
  soft morning light, 35mm photo" beats "a nice cat picture".
- Give 3 variants (e.g. photoreal, illustration, minimal flat vector)
  and one negative list (blurry, extra fingers, text artifacts,
  watermark) for tools that take one.
- Text inside images is unreliable: keep it short or add it afterwards.
- Match the target tool's syntax when known (aspect flags, weights); say
  which tool the prompt is written for.
- Do not copy living artists' names for style or real people's likeness;
  describe the look instead. Respect the owner's brand colours when given.
- Offer to generate with the configured image backend when one exists;
  otherwise return the prompts only.
