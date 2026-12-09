import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import gsc, seo
from envoyclaw.assistant.brain import Brain

HTML = """<html lang="en"><head><title>Annapurna Base Camp Trek Cost 2026</title>
<meta name="description" content="Short.">
<link rel="canonical" href="https://ex.com/abc">
<meta name="viewport" content="width=device-width">
<script type="application/ld+json">{}</script></head>
<body><h1><span>ABC</span> cost</h1><h1>Again</h1><h2>Permits</h2>
<img src=a.png><img src=b.png alt="ok">
<a href="/x">in</a><a href="https://other.com">out</a>
<p>%s</p></body></html>""" % ("word " * 50)


class SeoTest(unittest.TestCase):
    def test_parse_suggest(self):
        self.assertEqual(seo.parse_suggest('["q",["a","b"]]'), ["a", "b"])
        self.assertEqual(seo.parse_suggest("not json"), [])

    def test_parse_and_issues(self):
        p = seo.parse_page(HTML, "https://ex.com/abc")
        self.assertEqual(len(p["h1"]), 2)
        self.assertEqual(p["images_no_alt"], 1)
        self.assertEqual((p["internal_links"], p["external_links"]), (1, 1))
        self.assertEqual(p["jsonld"], 1)
        text = " ".join(seo.issues(p))
        self.assertIn("2 টা H1", text)
        self.assertIn("লেখা খুব কম", text)
        self.assertIn("meta description খুব ছোট", text)
        self.assertNotIn("No canonical", text)

    def test_audit_with_fake_fetch_and_errors(self):
        page, found = seo.audit("https://ex.com/abc",
                                fetch=lambda u: (200, HTML))
        self.assertTrue(found)
        with self.assertRaises(seo.SeoError):
            seo.audit("https://ex.com", fetch=lambda u: (404, ""))

    def test_private_hosts_refused(self):
        for u in ("http://127.0.0.1/", "http://localhost:8888/",
                  "ftp://example.com/", "http://169.254.169.254/"):
            with self.assertRaises(seo.SeoError):
                seo.audit(u)

    def test_competitors(self):
        def searcher(q, n):
            return [{"title": "T1", "url": "https://a.com/x", "snippet": ""},
                    {"title": "T2", "url": "https://b.com/y", "snippet": ""}]
        calls = []

        def fetch(u):
            calls.append(u)
            if "b.com" in u:
                return 500, ""
            return 200, HTML
        rows = seo.competitors("k", fetch=fetch, searcher=searcher)
        self.assertEqual(rows[0]["words"] > 0, True)
        self.assertIn("error", rows[1])
        out = seo.format_competitors("k", rows)
        self.assertIn("দেখা যায়নি", out)
        self.assertIn("1/2 পেজ এসেছে", out)


class FakeHttp:
    def __init__(self):
        self.urls = []

    def __call__(self, url, data=None, headers=None, timeout=30):
        self.urls.append(url)
        if url == gsc.TOKEN_URL:
            return {"access_token": "tok"}
        if url.endswith("/sites"):
            return {"siteEntry": [{"siteUrl": "sc-domain:calculatr.in"},
                                  {"siteUrl": "https://gotrek.world/"}]}
        return {"rows": [
            {"keys": ["emi calc"], "clicks": 1, "impressions": 500,
             "ctr": 0.002, "position": 8.4},
            {"keys": ["top"], "clicks": 90, "impressions": 900,
             "ctr": 0.1, "position": 1.2}]}


ENV = {"ENVOYCLAW_GSC_CLIENT_ID": "i", "ENVOYCLAW_GSC_CLIENT_SECRET": "s",
       "ENVOYCLAW_GSC_REFRESH_TOKEN": "r"}


class GscTest(unittest.TestCase):
    def test_not_configured(self):
        with self.assertRaises(gsc.GscError):
            gsc.Gsc(env={}).sites()

    def test_opportunities_and_resolve(self):
        g = gsc.Gsc(env=ENV, http=FakeHttp())
        rows = g.query("sc-domain:calculatr.in")
        opp = gsc.opportunities(rows)
        self.assertEqual([r["keys"][0] for r in opp], ["emi calc"])
        self.assertEqual(gsc.resolve_site(g.sites(), "calculatr"),
                         "sc-domain:calculatr.in")
        self.assertIsNone(gsc.resolve_site(g.sites(), "nope"))

    def test_only_readonly_endpoints(self):
        h = FakeHttp()
        g = gsc.Gsc(env=ENV, http=h)
        g.sites()
        g.query("https://gotrek.world/")
        for u in h.urls:
            self.assertTrue(u == gsc.TOKEN_URL or u.startswith(gsc.API))
            self.assertNotIn("sitemaps", u)

    def test_brain_routes(self):
        home = tempfile.mkdtemp()
        b = Brain(home)
        b.gsc = gsc.Gsc(env=ENV, http=FakeHttp())
        self.assertIn("calculatr.in", b.handle("o", "gsc sites"))
        out = b.handle("o", "gsc opportunities calculatr")
        self.assertIn("emi calc", out)
        self.assertNotIn("top:", out)
        self.assertIn("কোনো প্রপার্টি মেলেনি",
                      b.handle("o", "gsc queries zzz"))
        b.gsc = gsc.Gsc(env={})
        self.assertIn("search console connect koro", b.handle("o", "gsc sites"))
        self.assertIn("Usage", b.handle("o", "audit"))
        self.assertIn("সাইটটা খুলতে পারিনি", b.handle("o", "audit http://127.0.0.1"))
        self.assertIn("- seo:", b.handle("o", "help"))
        from envoyclaw.assistant.capabilities import Capability
        b.registry.register(Capability("edit", "x", lambda a: "ran",
                                       writes=True))
        self.assertIn("preview", b.handle("o", "edit site"))


if __name__ == "__main__":
    unittest.main()
