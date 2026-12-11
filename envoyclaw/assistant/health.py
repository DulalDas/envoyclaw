"""Website health check: status + redirects, response time, SSL expiry,
security headers, robots/sitemap, and a capped sample of broken links.
Read-only, one page, public hosts only (same guard as the SEO audit).

Standard library only.
"""

import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .seo import SeoError, _check_public

SAMPLE_LINKS = 15
SEC_HEADERS = ("strict-transport-security", "content-security-policy",
               "x-content-type-options", "x-frame-options")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def fetch(url, method="GET", timeout=15):
    """Returns (status, headers_dict_lower, body_bytes, seconds)."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, method=method, headers={
        "User-Agent": "EnvoyClaw-health/1.0"})
    t0 = time.time()
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(400000) if method == "GET" else b""
            return r.status, {k.lower(): v for k, v in r.headers.items()}, \
                body, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, b"", \
            time.time() - t0
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, {}, b"", time.time() - t0


def cert_days_left(host, port=443, now=None):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=10) as s:
            with ctx.wrap_socket(s, server_hostname=host) as ss:
                cert = ss.getpeercert()
        end = ssl.cert_time_to_seconds(cert["notAfter"])
        issuer = dict(x[0] for x in cert.get("issuer", ()))
        return int((end - (now or time.time())) / 86400), \
            issuer.get("organizationName", "?")
    except (ssl.SSLError, OSError, KeyError, ValueError):
        return None, "?"


def check(url, fetch_fn=None, cert_fn=None, now=None):
    """Returns a list of (check, result, verdict) rows. verdict is one
    of OK, NOTE, SOON, URGENT."""
    fetch_fn = fetch_fn or fetch
    cert_fn = cert_fn or cert_days_left
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if fetch_fn is fetch:
        _check_public(url)
    rows = []
    chain = []
    cur = url
    status, hdr, body, secs = 0, {}, b"", 0.0
    for _ in range(6):
        status, hdr, body, secs = fetch_fn(cur)
        chain.append("%d %s" % (status, cur[:70]))
        if status in (301, 302, 303, 307, 308) and hdr.get("location"):
            cur = urllib.parse.urljoin(cur, hdr["location"])
            if fetch_fn is fetch:
                _check_public(cur)
            continue
        break
    verdict = "OK" if 200 <= status < 300 else "URGENT"
    rows.append(("status", " -> ".join(chain) if status else
                 "no response (down or blocked)", verdict if status else
                 "URGENT"))
    if not status:
        return rows
    rows.append(("response time", "%.2fs" % secs,
                 "OK" if secs < 2 else "NOTE"))
    host = urllib.parse.urlparse(cur).hostname
    if cur.startswith("https://"):
        days, issuer = cert_fn(host, now=now) if cert_fn is cert_days_left \
            else cert_fn(host)
        if days is None:
            rows.append(("ssl", "certificate could not be verified",
                         "URGENT"))
        else:
            v = "URGENT" if days < 14 else "SOON" if days < 30 else "OK"
            rows.append(("ssl", "%d days left (%s)" % (days, issuer), v))
    else:
        rows.append(("ssl", "page is served over plain http", "URGENT"))
    missing = [h for h in SEC_HEADERS if h not in hdr]
    rows.append(("security headers", "missing: " + ", ".join(missing)
                 if missing else "all present",
                 "NOTE" if missing else "OK"))
    base = "%s://%s" % (urllib.parse.urlparse(cur).scheme,
                        urllib.parse.urlparse(cur).netloc)
    for name in ("robots.txt", "sitemap.xml"):
        st, _, _, _ = fetch_fn(base + "/" + name)
        rows.append((name, "found" if st == 200 else "missing (%d)" % st,
                     "OK" if st == 200 else "NOTE"))
    import re
    html = body.decode("utf-8", "replace")
    links = [urllib.parse.urljoin(cur, h) for h in
             re.findall(r'(?i)<a\s[^>]*href=["\']([^"\'#]+)', html)][:200]
    seen, bad = set(), []
    for l in links:
        href = l
        if not href.startswith("http") or href in seen:
            continue
        seen.add(href)
        if len(seen) > SAMPLE_LINKS:
            break
        st, _, _, _ = fetch_fn(href)
        if st == 0 or st >= 400:
            bad.append("%d %s" % (st, href[:70]))
    rows.append(("links (sample of %d)" % min(len(seen), SAMPLE_LINKS),
                 "broken: " + "; ".join(bad) if bad else "none broken",
                 "SOON" if bad else "OK"))
    return rows


ROW_BN = {"status": "\u09b8\u09cd\u099f\u09cd\u09af\u09be\u099f\u09be\u09b8",
          "response time": "\u09b0\u09c7\u09b8\u09aa\u09a8\u09cd\u09b8 \u099f\u09be\u0987\u09ae",
          "ssl": "SSL",
          "security headers": "\u09b8\u09bf\u0995\u09bf\u0989\u09b0\u09bf\u099f\u09bf \u09b9\u09c7\u09a1\u09be\u09b0"}
VERDICT_BN = {"OK": "\u09a0\u09bf\u0995", "NOTE": "\u0996\u09c7\u09df\u09be\u09b2",
              "SOON": "\u09b6\u09bf\u0997\u0997\u09bf\u09b0",
              "URGENT": "\u099c\u09b0\u09c1\u09b0\u09bf"}
VALUE_BN = (
    ("no response (down or blocked)",
     "\u09b8\u09be\u09dc\u09be \u09a6\u09bf\u099a\u09cd\u099b\u09c7 \u09a8\u09be (\u09a1\u09be\u0989\u09a8 \u09ac\u09be \u09ac\u09cd\u09b2\u0995\u09a1)"),
    ("all present", "\u09b8\u09ac \u0986\u099b\u09c7"),
    ("broken:", "\u09ad\u09be\u0999\u09be:"),
    ("certificate could not be verified",
     "\u09b8\u09be\u09b0\u09cd\u099f\u09bf\u09ab\u09bf\u0995\u09c7\u099f \u09af\u09be\u099a\u09be\u0987 \u0995\u09b0\u09be \u09af\u09be\u09df\u09a8\u09bf"),
    ("page is served over plain http",
     "\u09aa\u09c7\u099c\u099f\u09be \u09aa\u09cd\u09b2\u09c7\u0987\u09a8 http-\u09a4\u09c7 \u099a\u09b2\u099b\u09c7"),
    ("days left", "\u09a6\u09bf\u09a8 \u09ac\u09be\u0995\u09bf"),
    ("missing:", "\u09a8\u09c7\u0987:"),
    ("missing", "\u09a8\u09c7\u0987"),
    ("found", "\u0986\u099b\u09c7"),
    ("none broken", "\u0995\u09cb\u09a8\u09cb\u099f\u09be \u09ad\u09be\u0999\u09be \u09a8\u09c7\u0987"),
)


def _row_name(name):
    if name in ROW_BN:
        return ROW_BN[name]
    m = re.match(r"links \(sample of (\d+)\)", name)
    if m:
        return "\u09b2\u09bf\u0999\u09cd\u0995 (%s\u099f\u09be\u09b0 \u09a8\u09ae\u09c1\u09a8\u09be)" % m.group(1)
    return name


def _row_value(text):
    out = str(text)
    for en, bn in VALUE_BN:
        out = out.replace(en, bn)
    return out


def format_rows(url, rows):
    """Bengali rendering: he reads Bangla, so no English labels here."""
    lines = ["\u09b9\u09c7\u09b2\u09a5 \u099a\u09c7\u0995: %s" % url]
    for name, res, v in rows:
        lines.append("[%s] %s: %s" % (VERDICT_BN.get(v, v), _row_name(name),
                                      _row_value(res)))
    worst = [r for r in rows if r[2] in ("URGENT", "SOON")]
    lines.append("\u09b0\u09be\u09df: " + (
        "%d\u099f\u09be \u099c\u09be\u09df\u0997\u09be\u09df \u09a8\u099c\u09b0 \u09a6\u09bf\u09a4\u09c7 \u09b9\u09ac\u09c7" % len(worst)
        if worst else "\u09b8\u09ac \u09a0\u09bf\u0995"))
    return "\n".join(lines)
