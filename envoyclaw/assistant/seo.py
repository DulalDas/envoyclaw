"""SEO research, read-only. Keyword ideas, SERP competitors, on-page audit.

Everything here only reads: public search suggestions, your SearXNG, and
GET requests for public pages. Nothing is ever written to a site.

Standard library only.
"""

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .research import USER_AGENT, search

SUGGEST_URL = "https://suggestqueries.google.com/complete/search?client=firefox&q="
MAX_PAGE_BYTES = 1500000


class SeoError(IOError):
    pass


def _get(url, timeout=20, max_bytes=MAX_PAGE_BYTES):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes)
        return resp.status, raw.decode("utf-8", errors="replace")


# ---------- keyword ideas ----------

def parse_suggest(body):
    """Google suggest JSON: ["q", ["s1", "s2", ...], ...]."""
    try:
        data = json.loads(body)
    except ValueError:
        return []
    if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
        return [s for s in data[1] if isinstance(s, str)]
    return []


def keyword_ideas(seed, expand=("", " for", " vs", " best", " how to"),
                  limit=25):
    """Autocomplete suggestions for the seed plus a few modifiers.
    Returns a de-duplicated list. Raises SeoError if nothing came back."""
    seen, out, errors = set(), [], 0
    for mod in expand:
        q = (seed + mod) if mod else seed
        try:
            _, body = _get(SUGGEST_URL + urllib.parse.quote(q), timeout=10)
        except (IOError, OSError, ValueError):
            errors += 1
            continue
        for s in parse_suggest(body):
            key = s.lower().strip()
            if key and key not in seen:
                seen.add(key)
                out.append(s)
    if not out:
        raise SeoError("no keyword suggestions available (%d lookups "
                       "failed)" % errors)
    return out[:limit]


# ---------- on-page audit ----------

class _PageParser(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self)
        self.title = ""
        self.meta = {}
        self.canonical = ""
        self.h1, self.h2 = [], []
        self.imgs = 0
        self.imgs_no_alt = 0
        self.links = []
        self.jsonld = 0
        self.lang = ""
        self.viewport = False
        self.text = []
        self._tag = None
        self._skip = 0
        self._buf = ""

    def handle_starttag(self, tag, attrs):
        a = dict((k.lower(), v or "") for k, v in attrs)
        if tag in ("title", "h1", "h2"):
            self._buf = ""
        if tag in ("script", "style", "noscript"):
            self._skip += 1
            if tag == "script" and "ld+json" in a.get("type", ""):
                self.jsonld += 1
        elif tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            if name:
                self.meta[name] = a.get("content", "")
            if name == "viewport":
                self.viewport = True
        elif tag == "link" and "canonical" in a.get("rel", "").lower():
            self.canonical = a.get("href", "")
        elif tag == "img":
            self.imgs += 1
            # alt="" is a valid decorative image; only a missing alt
            # attribute on a non-hidden image is a finding.
            if "alt" not in a and a.get("aria-hidden") != "true":
                self.imgs_no_alt += 1
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag not in ("title", "h1", "h2"):
            return
        text = re.sub(r"\s+", " ", self._buf).strip()
        if tag == "title" and not self.title:
            self.title = text
        elif tag == "h1" and text:
            self.h1.append(text)
        elif tag == "h2" and text:
            self.h2.append(text)
        self._buf = ""

    def handle_data(self, data):
        if self._skip:
            return
        self._buf += data
        self.text.append(data)


def parse_page(html, url=""):
    p = _PageParser()
    try:
        p.feed(html)
    except Exception:  # broken markup must not crash an audit
        pass
    words = len(re.findall(r"\w+", " ".join(p.text)))
    host = urllib.parse.urlparse(url).netloc
    internal = external = 0
    for href in p.links:
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        h = urllib.parse.urlparse(urllib.parse.urljoin(url, href)).netloc
        if not h or h == host:
            internal += 1
        else:
            external += 1
    return {
        "url": url, "title": p.title,
        "description": p.meta.get("description", ""),
        "canonical": p.canonical, "h1": p.h1, "h2_count": len(p.h2),
        "words": words, "images": p.imgs, "images_no_alt": p.imgs_no_alt,
        "internal_links": internal, "external_links": external,
        "jsonld": p.jsonld, "lang": p.lang, "viewport": p.viewport,
        "robots": p.meta.get("robots", ""),
        "og_title": bool(p.meta.get("og:title")),
    }


def issues(page):
    """Plain, checkable on-page findings. Each line is a fact about the
    page, not a ranking promise."""
    out = []
    t, d = page["title"], page["description"]
    if not t:
        out.append("No <title>.")
    elif len(t) > 60:
        out.append("Title is %d chars (about 60 or fewer shows fully)."
                   % len(t))
    elif len(t) < 20:
        out.append("Title is short (%d chars)." % len(t))
    if not d:
        out.append("No meta description.")
    elif len(d) > 160:
        out.append("Meta description is %d chars (about 160 or fewer)."
                   % len(d))
    elif len(d) < 70:
        out.append("Meta description is short (%d chars)." % len(d))
    if not page["h1"]:
        out.append("No H1.")
    elif len(page["h1"]) > 1:
        out.append("%d H1 tags (one is usual)." % len(page["h1"]))
    if not page["canonical"]:
        out.append("No canonical link.")
    if page["words"] < 300:
        out.append("Thin content: %d words." % page["words"])
    if page["images_no_alt"]:
        out.append("%d of %d images have no alt text."
                   % (page["images_no_alt"], page["images"]))
    if not page["viewport"]:
        out.append("No mobile viewport meta tag.")
    if not page["jsonld"]:
        out.append("No JSON-LD structured data.")
    if "noindex" in page["robots"].lower():
        out.append("robots meta says noindex: Google is told to skip this.")
    if not page["lang"]:
        out.append("No lang attribute on <html>.")
    return out


def _check_public(url):
    """Refuse non-http(s) and private/loopback hosts so a pasted URL can
    never be used to probe the server's own network."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise SeoError("only http(s) URLs can be audited")
    try:
        infos = socket.getaddrinfo(u.hostname, None)
    except OSError as e:
        raise SeoError("cannot resolve %s: %s" % (u.hostname, e))
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast):
            raise SeoError("%s is not a public address" % u.hostname)


def audit(url, fetch=None):
    """Fetch one public page and return (page_dict, issue_list)."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if fetch is None:
        _check_public(url)
        fetch = _get
    try:
        status, html = fetch(url)
    except (urllib.error.URLError, OSError) as e:
        raise SeoError("could not fetch %s: %s" % (url, e))
    if status != 200:
        raise SeoError("%s returned HTTP %s" % (url, status))
    page = parse_page(html, url)
    return page, issues(page)


def format_audit(page, found):
    lines = ["SEO audit: %s" % page["url"],
             "Title: %s" % (page["title"] or "-"),
             "Description: %s" % (page["description"][:120] or "-"),
             "H1: %s | H2s: %d | words: %d | links in/out: %d/%d"
             % ("; ".join(page["h1"])[:80] or "-", page["h2_count"],
                page["words"], page["internal_links"],
                page["external_links"])]
    if found:
        lines.append("")
        lines.append("Findings:")
        lines += ["- " + f for f in found]
    else:
        lines.append("\nNo basic on-page problems found.")
    return "\n".join(lines)


# ---------- competitors ----------

def _domain(url):
    return urllib.parse.urlparse(url).netloc.lower().replace("www.", "")


def competitors(keyword, limit=5, fetch=None, searcher=None):
    """Top search results for a keyword with a quick on-page profile of
    each. Returns a list of dicts; pages that fail to load are listed
    with an error instead of being dropped."""
    results = (searcher or search)(keyword, limit)
    rows = []
    for r in results[:limit]:
        row = {"rank": len(rows) + 1, "url": r["url"],
               "domain": _domain(r["url"]), "serp_title": r["title"]}
        try:
            page, _ = audit(r["url"], fetch=fetch)
            row.update(words=page["words"], h2_count=page["h2_count"],
                       title=page["title"], has_schema=bool(page["jsonld"]))
        except SeoError as e:
            row["error"] = str(e)[:120]
        rows.append(row)
    return rows


def format_competitors(keyword, rows):
    lines = ['Top results for "%s":' % keyword]
    ok = [r for r in rows if "words" in r]
    for r in rows:
        if "words" in r:
            lines.append("%d. %s - %d words, %d H2, schema: %s\n   %s"
                         % (r["rank"], r["domain"], r["words"],
                            r["h2_count"], "yes" if r["has_schema"]
                            else "no", r["url"]))
        else:
            lines.append("%d. %s - not profiled (%s)\n   %s"
                         % (r["rank"], r["domain"], r.get("error", ""),
                            r["url"]))
    if ok:
        ws = sorted(r["words"] for r in ok)
        med = ws[len(ws) // 2] if len(ws) % 2 else (
            ws[len(ws) // 2 - 1] + ws[len(ws) // 2]) // 2
        lines.append("\nMedian length of the profiled pages: %d words "
                     "(%d of %d loaded; word counts include page chrome, "
                     "so treat as rough)." % (med, len(ok), len(rows)))
    return "\n".join(lines)
