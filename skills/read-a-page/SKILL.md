---
name: read-a-page
description: Read a single web page accurately and cheaply - choose between API, fetch, extraction and browser, detect JavaScript-rendered, blocked or truncated pages, read by page type, and quote values with their context. Use whenever a task needs the content of one page.
---

# Read a page

Reading is the foundation. Most wrong answers come from reading the wrong thing, too little of it, or a stale copy, not from reasoning.

## Step 1: pick the method (stop at the first that works)

1. **API, feed or export.** Look for `rel="alternate"` RSS or Atom, `/feed`, `sitemap.xml`, a CSV or JSON download, a documented API. Cheaper and more reliable than scraping. Check the site note in `sites/` if one exists.
2. **Plain fetch + extraction.** `python readable_web.py URL` for Markdown, or `--format json` for the page card (outline, tables, forms, audited links, hazards, token estimate).
3. **Headless render.** Only when the content is built by JavaScript. `--render` handles simple cases with a local Chrome.
4. **Interactive browser.** Only for filters, multi-step flows, or sessions. Still read text first.
5. **Screenshot and vision.** Charts, canvas, text inside images, or when stuck. Never the default.

**Is it JavaScript-rendered?** Fetch it and search the raw HTML for a sentence you can see in the browser. Missing means yes. Other signs: tiny text, a bare `<div id="root">`, "Loading...", "enable JavaScript". Look in the network log for an `application/json` call and use that URL directly if the terms allow.

## Step 2: triage and size it before you read it

Run `--triage` first. It names the page type, the risk action (stop on `pause_and_report` or `hand_off_to_human`), the freshness level and the next steps.

Check `approx_tokens` in the page card. Under about 3,000: read it all. Larger: read the outline, then pull only the sections you need, or use `--budget N` to keep headings, tables and the best paragraphs, or `--chunk N` to read the whole thing in order. Say which you did.

## Step 3: read by page type

| Page type | Read | Watch out for |
|---|---|---|
| Article or docs | Outline, then the relevant section | Publication and "last updated" dates, version numbers |
| Product or price | Price block, availability, shipping, variants | Tax-inclusive or not, currency, "from" prices, per-unit vs total |
| Table or listing | Use `--tables-json`, never eyeball | Merged headers, footnotes, units in the header |
| Search results | Titles, snippets, then open the best | Ads and sponsored rows, personalised order |
| Forum or Q and A | Accepted or top answer plus dates | Old answers for old versions, comments that correct the answer |
| PDF | Extract text with a PDF tool | Scanned pages need OCR, never screenshot page by page |
| Government or legal | Effective date, jurisdiction, exceptions | Summary pages that differ from the full text |

## Step 4: quote with context

A bare value is a trap. Attach what makes it true: currency and tax status, the date, the unit, the region, the plan or variant, and the condition ("per person, twin share, excluding fees").

## Step 5: know what you did not read

Before you answer, ask: did I see the whole page, or only the top? Did a cookie wall, paywall, lazy-load, accordion or iframe hide content? Was the list truncated? Say so plainly. "I read the first 20 of an unknown number of results" is a fine sentence. A guess presented as a reading is not.

## Common traps

- Reading the navigation, footer or cookie text as if it were the content.
- Trusting the first search snippet instead of the page.
- Different content for you than for the user (location, language, A/B test, login state). Report the conditions.
- Cached or syndicated copies older than the original.
- Duplicate pages with different canonical URLs. Prefer the canonical one and say so.

## Output

State the answer first, then the evidence: value, URL, read time, section. For the full shape use the answer report in `web-use-rules/references/report-templates.md`. For freshness and cross-checking use `verify-and-cite`.

---
Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
