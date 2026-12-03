"""Web research with sourced answers, using free keyless search only.

Search backends are tried in order until one returns results:

1. SearXNG: your own instance (ENVOYCLAW_SEARXNG_URL, comma separated
   for several) first, then a short list of public instances. Public
   instances often rate-limit or disable the JSON API for server IPs, so
   they are best-effort. A self-hosted SearXNG is the reliable option.
2. DuckDuckGo HTML search. Works from many home connections, but
   DuckDuckGo challenges most datacenter/VPS IPs ("anomaly" page).
3. Wikipedia search (official API, no key, works from servers). It only
   covers encyclopedia topics, so it is the last resort, and the output
   says which backend answered.

If every backend fails you get an error listing why, never a made-up
"no results". Result pages are fetched and excerpts pulled, then the
configured model writes a summary that cites its URLs. With no model
configured you get the raw results.

Standard library only.
"""

import html as htmlmod
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

SEARCH_URL = "https://html.duckduckgo.com/html/?q="
WIKI_API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "EnvoyClaw/0.1 (+https://github.com/DulalDas/envoyclaw)"
# Best-effort public instances (see https://searx.space). They change
# and throttle often; set ENVOYCLAW_SEARXNG_URL to use your own.
PUBLIC_SEARXNG = [
    "https://search.hbubli.cc",
    "https://search.chocolatemoo53.com",
    "https://searx.be",
]


class SearchError(IOError):
    """Raised when every search backend failed."""


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def searxng_instances():
    own = [u.strip().rstrip("/") for u in
           os.environ.get("ENVOYCLAW_SEARXNG_URL", "").split(",")
           if u.strip()]
    return own + [u for u in PUBLIC_SEARXNG if u not in own]


def search_searxng(query, base, limit=5):
    """One SearXNG instance via its JSON API."""
    url = "%s/search?format=json&q=%s" % (base, urllib.parse.quote(query))
    status, body = _get(url)
    try:
        data = json.loads(body)
    except ValueError:
        raise IOError("%s did not return JSON (JSON API disabled or "
                      "bot check)" % base)
    return parse_searxng(data, limit)


def parse_searxng(data, limit=5):
    out = []
    for r in data.get("results", []):
        url, title = r.get("url"), r.get("title")
        if url and title:
            out.append({"title": title.strip(), "url": url,
                        "snippet": (r.get("content") or "").strip()})
        if len(out) >= limit:
            break
    return out


def search_ddg(query, limit=5):
    """DuckDuckGo HTML search. Returns [{"title", "url", "snippet"}]."""
    status, html = _get(SEARCH_URL + urllib.parse.quote(query), timeout=30)
    if status != 200 or "anomaly" in html[:3000].lower():
        raise IOError("DuckDuckGo is throttling automated requests from "
                      "this IP (anomaly challenge; common on datacenter "
                      "IPs)")
    return parse_results(html, limit)


def search_wikipedia(query, limit=5):
    """Wikipedia article search via the official API."""
    url = "%s?action=query&list=search&format=json&utf8=1&srlimit=%d&srsearch=%s" % (
        WIKI_API, limit, urllib.parse.quote(query))
    status, body = _get(url)
    return parse_wikipedia(json.loads(body), limit)


def parse_wikipedia(data, limit=5):
    out = []
    for r in data.get("query", {}).get("search", []):
        title = r.get("title")
        if not title:
            continue
        snippet = htmlmod.unescape(_strip_tags(r.get("snippet", "")))
        out.append({"title": title,
                    "url": "https://en.wikipedia.org/wiki/" +
                           urllib.parse.quote(title.replace(" ", "_")),
                    "snippet": snippet.strip()})
        if len(out) >= limit:
            break
    return out


def search(query, limit=5, with_backend=False):
    """Try each backend in order. Returns results (or (results, backend)
    when with_backend). Raises SearchError if every backend fails or
    returns nothing; the message lists each failure."""
    attempts = [("SearXNG %s" % b, lambda b=b: search_searxng(query, b, limit))
                for b in searxng_instances()]
    attempts.append(("DuckDuckGo", lambda: search_ddg(query, limit)))
    attempts.append(("Wikipedia", lambda: search_wikipedia(query, limit)))
    failures = []
    for name, fn in attempts:
        try:
            results = fn()
        except (IOError, OSError, ValueError) as e:
            failures.append("%s: %s" % (name, e))
            continue
        if results:
            return (results, name) if with_backend else results
        failures.append("%s: no results" % name)
    raise SearchError("all search backends failed: " + "; ".join(failures))


def parse_results(html, limit=5):
    """Parse the DuckDuckGo HTML results page. Kept separate from
    fetch() so it can be tested offline with a fixture."""
    results = []
    blocks = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
        r'(.*?)(?=<a[^>]*class="result__a"|$)',
        html, re.DOTALL)
    for href, title_html, rest in blocks:
        url = _unwrap_ddg_link(href)
        title = _strip_tags(title_html)
        snip_m = re.search(r'class="result__snippet"[^>]*>(.*?)</a>',
                           rest, re.DOTALL)
        snippet = _strip_tags(snip_m.group(1)) if snip_m else ""
        if url and title:
            results.append({"title": title.strip(), "url": url,
                            "snippet": snippet.strip()})
        if len(results) >= limit:
            break
    return results


def fetch_excerpt(url, max_chars=3000):
    """Fetch a page and return visible-ish text, truncated."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError):
        return ""
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = _strip_tags(html)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def research(query, chain=None, limit=5):
    """Search, fetch, and (with a model) synthesize. Returns (text, sources)."""
    results, backend = search(query, limit, with_backend=True)
    sources = [r["url"] for r in results]
    if not results:
        return "No results found for: %s" % query, []
    if chain is None:
        lines = ["Results for: %s (via %s)" % (query, backend), ""]
        for r in results:
            lines.append("- %s\n  %s\n  %s" % (r["title"], r["url"],
                                               r["snippet"][:200]))
        return "\n".join(lines), sources
    context = []
    for r in results[:3]:
        excerpt = fetch_excerpt(r["url"])
        if excerpt:
            context.append("SOURCE %s:\n%s" % (r["url"], excerpt[:1500]))
    prompt = ("Answer the query using ONLY the sources below. Cite the "
              "source URL for every claim. If the sources do not answer "
              "it, say so.\n\nQUERY: %s\n\n%s"
              % (query, "\n\n".join(context)))
    answer = chain.chat([{"role": "user", "content": prompt}],
                        max_tokens=1024)
    if backend == "Wikipedia":
        answer += ("\n\n(Search fell back to Wikipedia only; other "
                   "search backends were unavailable.)")
    return answer, sources


def _unwrap_ddg_link(href):
    m = re.search(r"uddg=([^&]+)", href)
    if m:
        return urllib.parse.unquote(m.group(1))
    return href


def _strip_tags(html):
    return re.sub(r"<[^>]+>", "", html)
