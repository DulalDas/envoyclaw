---
name: verify-and-cite
description: Make every web-sourced claim checkable - stamp each fact with its URL and read time, judge source quality, spot stale or undated data, cross-check what matters, and word each claim to match its confidence. Use whenever you state a price, date, policy, number, quote or any fact that came from a web page.
---

# Verify and cite

Most wrong web answers are not hallucinations. They are true-once facts: cached, stale, regional, or from the wrong source. This skill keeps you honest about all of that.

## 1. Stamp every fact

For anything that can change, keep three things: **value, URL, time read**. Use the page card's `fetched_at`, not the time the task began.

> Economy fare is ₹1,450 (irctc.co.in results page, read 2026-12-12 08:40 IST; no validity window shown).

A bare number forces the user to trust you. A stamped number lets them decide.

## 2. Judge the source

| Tier | Source | Use it for |
|---|---|---|
| 1 | The primary: the official site, the filing, the regulator, the maintainer's docs, the API itself | Facts, prices, rules, versions |
| 2 | Reputable secondary: established news, standards bodies, encyclopedias that cite primaries | Context, background, to locate a primary |
| 3 | Aggregators, forums, reviews, social posts | Leads and sentiment, not facts. Say so |
| 4 | Unsigned, undated, scraped, AI-generated or SEO-farm pages | Do not rely. Mention only as a lead |

Prefer the primary. If you could only reach tier 3 or 4, say that in the answer.

## 3. Read the freshness signals

- `published_time`, "Last updated", "Last reviewed", version numbers, changelogs.
- Wording like "from", "per night", "excluding fees", "prices may vary", "currently unavailable".
- Fast-moving domains (prices, travel, software versions, tax, opening hours, laws) older than a few months deserve suspicion.
- **No date at all:** say "undated", never assume current.

## 4. Re-read versus reuse

Re-read the live page, not your notes, when the answer drives an action or will be repeated to someone: a purchase, booking, deadline, payment, contact detail, legal, medical or financial fact. Reuse a cached read only when nothing could have changed and the cost of being wrong is small. A cache answers "what did it say", never "what does it say now". To prove a change, diff two snapshots with `readable-web ... diff before after`.

## 5. Cross-check what matters

- Two independent sources for any claim that drives a decision or looks surprising.
- Independent means not copying each other. Three sites quoting one press release are one source.
- If sources disagree: report both with their dates, say which you trust and why (primary, newer, more specific), and do not average them.
- Numbers: recompute totals and conversions by running code, not by eye.

## 6. Word claims to match the evidence

| Evidence | Wording |
|---|---|
| Primary, fresh, read directly | "The site states..." |
| One secondary source | "According to X, ..." |
| Inferred from several pages | "This suggests..." plus the reasoning |
| Could not verify | "I could not confirm..." plus what you tried |
| Conflicting | "Sources differ: A says..., B says..." |

Never upgrade a guess into a fact. Never hide a gap.

## 7. Dates, weekdays, time zones

Write `YYYY-MM-DD`. Compute weekdays, never recall them. Name the zone for any time that matters, and note when the venue's zone differs from the user's. "Tomorrow" is the user's tomorrow.

## 8. Citation format

End with a short **Sources** list: title, URL, read time. Quote sparingly and exactly, with the section. Do not cite a page you did not open. Do not invent a URL.

---
Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
