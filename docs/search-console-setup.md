# Search Console connection (read-only)

Without this, `gsc` says "not connected"; `seo`, `audit`, `competitors`
and the rest still work, and the morning briefing says Search Console is
not connected. Do this once (about 10 minutes):

1. console.cloud.google.com: create a project. APIs & Services > Library
   > enable "Google Search Console API".
2. APIs & Services > OAuth consent screen: type External, add your own
   Google account as a test user, add scope `.../auth/webmasters.readonly`.
   **Then click "Publish app" (In production).** If you leave it in
   "Testing", Google expires the token after 7 days and the briefing
   quietly loses its search data. Unverified is fine for your own
   account: on the consent page choose Advanced > continue.
3. Credentials > Create credentials > OAuth client ID > "Desktop app".
   Copy the client id and secret.
4. Phone only? Run from the server in two steps instead:
   `python3 scripts/gsc_token.py url CLIENT_ID` prints a link; open it on
   the phone, sign in, and when the page fails to load (expected) copy
   the full address from the address bar. Then immediately run
   `python3 scripts/gsc_token.py exchange CLIENT_ID CLIENT_SECRET "<address>"`.
   With a computer: run
   `python3 scripts/gsc_token.py CLIENT_ID CLIENT_SECRET`
   Sign in with the Google account that owns the properties. It prints
   `ENVOYCLAW_GSC_REFRESH_TOKEN=...`.
5. Add three lines to the service environment file on the server (never
   the repo, never chat): `ENVOYCLAW_GSC_CLIENT_ID`,
   `ENVOYCLAW_GSC_CLIENT_SECRET`, `ENVOYCLAW_GSC_REFRESH_TOKEN`.
   Restart the service.
6. In chat: `gsc sites`, `gsc opportunities calculatr`. The 08:00
   briefing then includes clicks, impressions and top queries.

The account must be an owner or user on each property. Domain properties
appear as `sc-domain:example.com`. The code only calls the sites list
and the searchAnalytics query; it cannot change sitemaps or properties.
Data lags about 2 days, which the queries already allow for.
