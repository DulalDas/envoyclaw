# Search Console connection (read-only)

The `gsc` commands need a Google OAuth refresh token for the account
that owns your Search Console properties. Without it, `gsc` says it is
not connected; `seo`, `audit` and `competitors` still work.

1. Google Cloud Console: create a project, enable the "Google Search
   Console API".
2. Credentials: create an OAuth client (type "Desktop app"). Note the
   client id and secret. On the consent screen add your own Google
   account as a test user.
3. Get a refresh token once, with scope
   `https://www.googleapis.com/auth/webmasters.readonly`
   (the OAuth Playground with your own client works).
4. Put three variables in the service environment file, never the repo:
   `ENVOYCLAW_GSC_CLIENT_ID`, `ENVOYCLAW_GSC_CLIENT_SECRET`,
   `ENVOYCLAW_GSC_REFRESH_TOKEN`. Restart the service.
5. In chat: `gsc sites`, `gsc opportunities calculatr`.

The scope is read-only: the code only calls the sites list and the
searchAnalytics query. It cannot change sitemaps or properties.
