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
3. Credentials > Create credentials > OAuth client ID > "Web application".
   Under "Authorized redirect URIs" add
   `https://loadbro.net/envoyclaw-secret/gsc/callback` (the nginx path in
   front of the secrets listener; change it in config `gsc.callback_url`
   if your domain differs). Copy the client id and secret. A "Desktop
   app" client still works, but then the phone has to paste an address
   back into the chat (see the fallback below).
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

## Connect from the chat (no server shell, nothing to paste)
Once the OAuth client exists (steps 1-3, Web application, app published
"In production", Search Console API enabled), put the client id and secret
on the server with the secrets link ("secret ENVOYCLAW_GSC_CLIENT_ID",
"secret ENVOYCLAW_GSC_CLIENT_SECRET"), restart, then in Telegram say
"search console connect koro".

The bot replies with a Google consent link. Open it on the phone, sign in
and tap Allow. Google then redirects to
`https://loadbro.net/envoyclaw-secret/gsc/callback`, which nginx passes to
the secrets listener on 127.0.0.1:8766. The server exchanges the code at
once, checks Search Console with a real call, writes the refresh token to
the 600 secrets file, shows a small Bengali page ("connected" or why not)
and messages the chat "Search Console connected, N sites". No address to
copy, no message to delete.

Safety details: the state is random, kept only as sha256, valid 10 minutes,
single use and bound to the chat that asked; it is compared in constant
time. The code and the token are never logged, echoed or put in a page.
Pages are sent with `Cache-Control: no-store` and `Referrer-Policy:
no-referrer`.

### Desktop-client fallback (paste path)
If the OAuth client is a "Desktop app" (config `gsc.client_type:
"desktop"`), there is no HTTPS redirect: Google sends the phone to
`http://127.0.0.1:8765` (config `gsc.redirect_uri`), which does not load.
Copy that whole address and paste it into the chat. The bot deletes your
message when Telegram allows, exchanges the code and verifies it exactly as
above. The same paste is refused with a one-line "not needed" reply when a
Web application client is configured.
