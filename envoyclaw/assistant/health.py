"""Website health check: status + redirects, response time, SSL expiry,
security headers, robots/sitemap, and a capped sample of broken links.
Read-only, one page, public hosts only (same guard as the SEO audit).

Standard library only.
"""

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


def format_rows(url, rows):
    lines = ["Health check: %s" % url]
    for name, res, v in rows:
        lines.append("[%s] %s: %s" % (v, name, res))
    worst = [r for r in rows if r[2] in ("URGENT", "SOON")]
    lines.append("Verdict: " + ("needs attention (%d item(s))" % len(worst)
                                if worst else "healthy"))
    return "\n".join(lines)
