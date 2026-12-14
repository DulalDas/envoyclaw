---
name: human-handoff
description: Hand a step to the human cleanly when a page needs a login, CAPTCHA, payment, consent, message approval or other decision that is theirs. Prepare everything up to the wall, explain it in one message, then resume and verify. Use whenever a browser task hits one of these walls instead of trying to work around it.
---

# Human handoff

Some steps belong to the person. Doing them anyway breaks trust and often breaks the task. A good handoff makes their part one action, and makes your return seamless.

## Always hand off

| Wall | Why it is theirs |
|---|---|
| **Login, 2FA, passkey, password reset** | Their identity. They sign in, or give you credentials for exactly this site and step |
| **CAPTCHA, bot check, "verify you are human"** | Never solve, farm out or route around. Tell them the site requires a human check |
| **Payment, booking, subscription, donation, tip** | Spends money or agrees to a later charge. They approve the exact total |
| **Consent and declarations** | Terms checkboxes, age or identity declarations, cookie choices beyond least-permissive |
| **Messages, posts, reviews as the user** | They approve the recipient and the exact words |
| **Delete, cancel, close account, change settings** | Hard to undo |
| **Downloads, installs, permissions** | Running a file or granting access is their call |
| **Sensitive data they did not give you** | Identity, health, financial details |

## Do not over-ask

Hand off the wall, not the whole task. Do not ask for permission to read public pages, scroll, filter, compare, or fill the harmless fields they already gave you. Batch your questions: one clear message beats five interruptions. If a decision has a safe default, take it and say so.

## The handoff protocol

1. **Stop at the step.** Do not half-complete it. Do not click the final button "just to see".
2. **Prepare.** Get the page to the point where their part is one action: form filled up to the pay button, login page open, draft written and unsent.
3. **Message them once, in this shape:**
   - Where I stopped (site, page, step).
   - What it needs and why it is yours.
   - What is already done and what the page shows now (totals, names, dates, recipient).
   - Your one action.
   - What I will do when you tell me you are done.
4. **Wait.** Do not poll, nudge or try alternatives while they decide.
5. **Resume.** When they say they are done, re-read the page. Confirm the state with evidence (signed-in indicator, order number, sent message) before continuing. If the state is not what you expected, say so and ask.

## Make approval real

- For payments, state the exact amount, currency, payee, and what is included or excluded (taxes, fees, shipping).
- For messages, show the full text and the recipient.
- For irreversible actions, say what cannot be undone.
- Approval covers **that exact action**. A changed price, address or recipient needs a new approval.

## If they are not there

If the user cannot be reached, leave the page prepared and your report written, and finish the part of the task that needs no one. Never take the gated step on a guess that they would agree.

## Sessions and secrets

- Never reuse credentials across sites.
- Never write passwords, OTPs or card numbers into notes, logs, screenshots or reports.
- If a session expires mid-task, the form data may be gone: re-read state before continuing and ask them to sign in again.

Template: `web-use-rules/references/report-templates.md`, section 4.

---
Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
