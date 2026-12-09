"""Google Search Console, read-only (webmasters.readonly scope).

Auth uses an OAuth refresh token you create once for your own Google
account. Three environment variables (never the config file or repo):
  ENVOYCLAW_GSC_CLIENT_ID, ENVOYCLAW_GSC_CLIENT_SECRET,
  ENVOYCLAW_GSC_REFRESH_TOKEN
See docs/search-console-setup.md. Only the sites list and the
searchAnalytics query endpoint are called; nothing here can change a
property, sitemap or site.

Standard library only.
"""

import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import bn

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/webmasters/v3"


class GscError(IOError):
    pass


def configured(env=None):
    env = os.environ if env is None else env
    return all(env.get(k) for k in ("ENVOYCLAW_GSC_CLIENT_ID",
                                    "ENVOYCLAW_GSC_CLIENT_SECRET",
                                    "ENVOYCLAW_GSC_REFRESH_TOKEN"))


def _http(url, data=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # Never echo the request (it carries secrets); status only.
        if e.code == 400 and url == TOKEN_URL:
            raise GscError(
                "Google rejected the Search Console token (expired or "
                "revoked). If the OAuth app is still in 'Testing' mode "
                "tokens die after 7 days: publish it to 'In production' "
                "and make a new token (docs/search-console-setup.md).")
        if e.code == 403:
            raise GscError("Google says no access to that property: add "
                           "the connected account as a user in Search "
                           "Console.")
        raise GscError("Google API returned HTTP %d" % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GscError("Google API call failed: %s" % type(e).__name__)


class Gsc:
    def __init__(self, env=None, http=None):
        self.env = os.environ if env is None else env
        self.http = http or _http
        self._token = None

    def _access_token(self):
        if self._token:
            return self._token
        if not configured(self.env):
            raise GscError("Search Console is not connected yet "
                           "(see docs/search-console-setup.md)")
        body = urllib.parse.urlencode({
            "client_id": self.env["ENVOYCLAW_GSC_CLIENT_ID"],
            "client_secret": self.env["ENVOYCLAW_GSC_CLIENT_SECRET"],
            "refresh_token": self.env["ENVOYCLAW_GSC_REFRESH_TOKEN"],
            "grant_type": "refresh_token"}).encode()
        data = self.http(TOKEN_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded"})
        self._token = data.get("access_token")
        if not self._token:
            raise GscError("Google did not return an access token")
        return self._token

    def _auth(self):
        return {"Authorization": "Bearer " + self._access_token(),
                "Content-Type": "application/json"}

    def sites(self):
        data = self.http(API + "/sites", headers=self._auth())
        return [s["siteUrl"] for s in data.get("siteEntry", [])]

    def query(self, site, dimensions=("query",), days=28, limit=100):
        end = datetime.date.today() - datetime.timedelta(days=2)
        start = end - datetime.timedelta(days=days)
        body = json.dumps({"startDate": start.isoformat(),
                           "endDate": end.isoformat(),
                           "dimensions": list(dimensions),
                           "rowLimit": limit}).encode()
        url = "%s/sites/%s/searchAnalytics/query" % (
            API, urllib.parse.quote(site, safe=""))
        data = self.http(url, data=body, headers=self._auth())
        rows = []
        for r in data.get("rows", []):
            rows.append({"keys": r.get("keys", []),
                         "clicks": int(r.get("clicks", 0)),
                         "impressions": int(r.get("impressions", 0)),
                         "ctr": float(r.get("ctr", 0)),
                         "position": float(r.get("position", 0))})
        return rows


def opportunities(rows, min_impressions=30):
    """Queries already near page one that get impressions but few clicks:
    position 4-20 sorted by impressions. These are the cheapest wins."""
    out = [r for r in rows if 4 <= r["position"] <= 20
           and r["impressions"] >= min_impressions]
    return sorted(out, key=lambda r: -r["impressions"])


def format_rows(site, rows, title, n=10):
    """Bengali rows; `title` is a Bengali label from bn."""
    if not rows:
        return bn.rows_empty(title, site)
    lines = [bn.rows_title(title, site)]
    for r in rows[:n]:
        lines.append(bn.row_line(" / ".join(r["keys"])[:70], r["clicks"],
                                 r["impressions"], r["position"],
                                 r["ctr"] * 100))
    return "\n".join(lines)


def resolve_site(known, name):
    """Match a user-typed name ('calculatr') to a property."""
    name = name.strip().lower()
    for s in known:
        if name and name in s.lower():
            return s
    return None
