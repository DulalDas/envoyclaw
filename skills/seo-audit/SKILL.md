---
name: seo-audit
description: Audit one page or small site for on-page SEO problems and return a prioritized fix list.
---
# SEO audit

Use the built-in `audit <url>` capability first, then add judgment.

- Check: title (30-60 chars, unique, has the target keyword), meta
  description (70-160 chars), one H1, heading order, canonical URL,
  robots meta, image alt text, internal links, structured data, Open
  Graph tags, mobile viewport, page weight, HTTP status and redirects.
- Site level: robots.txt, sitemap.xml, https everywhere, www/non-www
  consistency, soft 404s.
- Rank problems: P1 blocks indexing or ranking (noindex, 4xx/5xx,
  canonical to the wrong page), P2 hurts relevance (title/H1/intent
  mismatch, thin content), P3 polish.
- Output: table `issue | where | why it matters | exact fix`. No
  generic advice: each line names the page and the element.
- Do not promise rankings. Say what the fix removes, not what traffic it
  will bring. Read-only: never edit the site without the owner's
  `edit` preview and approval.
