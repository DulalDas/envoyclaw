---
name: extract-data
description: Pull structured data off the web without losing or inventing anything - tables, lists, prices, dates and paginated results, with a schema first, units kept, completeness counted and uncertainty flagged. Use when a task needs more than one value, a comparison, or a dataset from web pages.
---

# Extract data

Extraction fails quietly: a missing row, a swapped column, a price without its currency. This skill makes failures loud.

## 1. Write the schema first

Before reading, list the fields you need and their types. Example: `name (text), price (number), currency (ISO code), per (night, person, unit), tax_included (yes, no, unknown), url, read_at`. Anything you cannot fill gets `unknown`, never a guess.

## 2. Prefer structure the page already has

1. An API, JSON endpoint or CSV export.
2. Embedded structured data: JSON-LD, microdata, `__NEXT_DATA__`-style blobs. Check they match what is visible.
3. Real HTML tables: `python readable_web.py URL --tables-json`.
4. Text extraction, then parse.
5. Vision, only for charts and images, and mark those values as read from an image.

## 3. Tables

- Keep the header row. Resolve merged or multi-level headers into one name per column.
- Units live in headers or footnotes. Carry them into every value.
- Read the footnotes. They change the meaning of numbers.
- A total row is not a data row. Exclude it from sums, then check it against your own sum.

## 4. Lists and pagination

- Find the page size and the total ("1-20 of 143"). If there is no total, say so.
- Page, scroll or follow "next" until the item count stops growing or the next link disappears.
- Record how many pages and items you collected. Compare with the stated total.
- Dedupe by a stable key (id, URL), not by position. Sponsored rows may repeat.
- Stop at a sensible cap and say you capped it. Respect rate limits between pages.

## 5. Prices, dates, quantities

| Thing | Normalise to | Always keep |
|---|---|---|
| Price | Number plus ISO currency (INR, GBP, USD) | Tax status, per-what, fees, the original string |
| Date | `YYYY-MM-DD` | Time zone, and whether it is a range |
| Duration | Minutes or ISO 8601 | The original wording |
| Quantity | Number plus unit | Pack size and what a unit is |

Never convert currency or units silently. If you convert, show the rate, its source and its date.

## 6. Validate before you hand it over

- Row count matches the stated or collected total.
- No empty key fields. No duplicates. Numbers parse. Dates are real dates.
- Spot-check three rows against the live page.
- Recompute any total or average yourself, by running code, not by eye.

## 7. Deliver

Hand over the data in the format asked (table, CSV, JSON), plus a short note: source URLs, read time, how many items, anything capped, missing or uncertain, and your confidence. Add a `source` and `read_at` column when rows come from different pages.

---
Created by [Dulal Das](https://www.facebook.com/share/1CJkZsQtna/).
