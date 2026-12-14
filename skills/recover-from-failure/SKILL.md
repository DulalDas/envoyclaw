---
name: recover-from-failure
description: Diagnose and recover when a web task goes wrong - blank or JavaScript pages, 403, 429, 5xx, timeouts, overlays, clicks that do nothing, paywalls, loops and drift - using a retry budget, an escalation ladder and an honest failure report. Use whenever a page is empty, blocked, stuck, inconsistent or not what the task needs.
---

# Recover from failure

Failures are normal on the web. The skill is not avoiding them. It is diagnosing fast, retrying sensibly, escalating cleanly, and never covering a failure with a guess.

## Triage: symptom, cause, move

| Symptom | Likely cause | Move |
|---|---|---|
| Blank page, "Loading...", tiny text | JavaScript rendering | Look for the JSON call behind it, then `--render` or a browser step. Wait for network idle |
| Text visible in browser, missing in fetch | Client-side rendering | Same as above |
| Only the first N items | Pagination or infinite scroll | Page or scroll until the count stops growing |
| Content missing inside a frame | Iframe or shadow DOM | Read the iframe URL, or use the accessibility tree |
| Cookie or newsletter overlay blocks the page | Overlay | Choose "Reject all" or "Necessary only", close pop-ups with X, never enter an email. Re-read |
| HTTP 403, "Access denied", bot check | Blocked | Do not hammer or fake headers. Try the official API, a feed, or ask the user to open it. CAPTCHA means handoff |
| HTTP 429 | Rate limited | Stop, wait the `Retry-After`, slow down |
| HTTP 404 | Typo, moved page, trailing slash | Check the URL, use site search, try the Wayback Machine for old pages. Say which source you used |
| HTTP 5xx or timeout | Site trouble | Retry twice with a growing delay, then report the site as down. Never report a timeout as "no results" |
| Login wall or paywall | Access control | Report it. Do not bypass. Hand off or find an open source |
| Click did nothing | Covered, disabled, page changed | Re-read the page, scroll it into view, retry once |
| Popup or new tab opened | Flow moved | Switch to it, finish, switch back |
| Download did not start | Blocked popup or a generate step | Check the downloads list and notices |
| Different content than the user sees | Location, language, A/B test, login state | Report the conditions |
| Session expired mid-task | Timeout | Form data may be gone. Re-check state, ask the user to sign in again |

## Retry budget

- **Same action, same page:** at most 1 retry after re-reading.
- **Network errors:** at most 2 retries with a growing delay (for example 2 s, then 6 s).
- **Same method, 3 failures:** change the method. Do not repeat it a fourth time.
- **Any state-changing action** (submit, send, pay): never blind-retry. Check whether it already happened first.

## Escalation ladder

1. Re-read the page. Is the state what you think it is?
2. Try the next method down the ladder (API, fetch, render, browser, screenshot).
3. Try an alternative source for the same fact.
4. Ask the user one specific question, with what you already tried.
5. Stop, and write the failure report.

## Loop breaker

If you repeat the same action 3 times with no change, or the last 5 steps did not move you closer to the goal: stop. Describe the current state in two sentences, say what you believe is wrong, and change approach or ask. Also stop if you drift to a page the task does not need (go back to the last good URL) or the task has grown beyond the request (re-read it).

## Never

- Never fake headers, rotate identities or hammer a site to get past a block.
- Never present a failed load as an empty result.
- Never fill a gap with a plausible guess.
- Never leave a half-finished state-changing step without saying so.

## Failure report

What you tried, in order, with status codes or error text. What you saw. Your best guess at the cause, labelled as a guess. The next best path, or the one question you need answered. A clear failure report beats a confident wrong answer every time. Template: `web-use-rules/references/report-templates.md`, section 3.

---
Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
