---
name: form-filling
description: Fill any web form from a field map, screenshot it, and submit only after approval.
---
# Form filling

Command: `flow run <site> <form> [:: key=value | ...]`.

- Spec: `type: form`, `url`, `fields` (selector + `value` / `env` /
  `arg` + optional `kind`: text, select, checkbox, contenteditable),
  `submit_selector`, optional `success_text`.
- Command arguments override nothing silently: a field takes its `arg`
  from the command, otherwise its configured value, otherwise the flow
  stops.
- Refuses forms asking for card numbers, CVV or IBAN. Payments,
  purchases and legal consent are the owner's to do.
- Shows a screenshot of the filled page and waits for "yes".
- With `success_text` set, the flow checks the confirmation appeared and
  reports honestly if it did not.
