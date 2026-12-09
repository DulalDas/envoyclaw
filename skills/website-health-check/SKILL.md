---
name: website-health-check
description: Check that a site is up, fast, secure and not broken: status, redirects, SSL expiry, response time, broken links.
---
# Website health check

Command: `health <url>` (built in). It reports HTTP status and redirect
chain, response time, SSL certificate expiry and issuer, key security
headers, robots.txt and sitemap presence, and broken links found on the
page (sampled).

- Read-only and polite: one page plus a capped sample of its links, no
  crawling, public hosts only.
- Judge: down or 5xx = urgent; certificate under 14 days = urgent, under
  30 = soon; slow (>2s first byte) = note; missing HSTS/CSP etc. = low.
- Report `check | result | verdict`, then the top 3 fixes.
- Schedule it: `flow schedule` is for browser flows; for plain checks use
  a cron job that runs `health <url>` and messages the owner only when
  something is not OK.
- Limits: from one location, so a regional outage can be missed; it
  does not run JavaScript.
