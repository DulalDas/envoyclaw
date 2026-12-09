---
name: translation
description: Translate with the right tone and consistent terms, and check the result for meaning drift.
---
# Translation

- Ask nothing you can infer: detect the source language, assume the
  target from the request, pick formal/informal from the context
  (business email vs. chat).
- Keep meaning, tone, names, numbers, dates, units and formatting
  (markdown, placeholders like {name}, URLs) exactly. Convert date and
  number formats to the target locale only when asked.
- For documents: build a short glossary of key terms first and use it
  consistently. Keep brand and product names untranslated.
- Idioms: translate the meaning, not the words. Flag anything ambiguous
  as a one-line note instead of guessing silently.
- Check pass: compare numbers and names between source and result
  (`diff` of extracted digits), and spot-check by translating three
  sentences back.
- Bengali/Banglish, Hindi and other scripts: keep the script the
  owner writes in unless told otherwise.
