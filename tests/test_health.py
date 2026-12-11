import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import health

HTML = b'<html><a href="https://x.test/ok">a</a><a href="https://x.test/bad">b</a></html>'


def fake(table):
    def f(url, method="GET", timeout=15):
        st, hdr, body = table.get(url, (404, {}, b""))
        return st, hdr, body, 0.3
    return f


class HealthTest(unittest.TestCase):
    def test_healthy_site_with_redirect(self):
        t = {"https://x.test": (301, {"location": "https://x.test/"}, b""),
             "https://x.test/": (200, {"strict-transport-security": "1",
                                       "content-security-policy": "1",
                                       "x-content-type-options": "1",
                                       "x-frame-options": "1"}, HTML),
             "https://x.test/robots.txt": (200, {}, b""),
             "https://x.test/sitemap.xml": (200, {}, b""),
             "https://x.test/ok": (200, {}, b""),
             "https://x.test/bad": (404, {}, b"")}
        rows = dict((n, (r, v)) for n, r, v in health.check(
            "https://x.test", fetch_fn=fake(t), cert_fn=lambda h: (90, "CA")))
        self.assertEqual(rows["status"][1], "OK")
        self.assertIn("301", rows["status"][0])
        self.assertEqual(rows["ssl"][1], "OK")
        self.assertEqual(rows["security headers"][1], "OK")
        links = [v for k, v in rows.items() if k.startswith("links")][0]
        self.assertIn("404 https://x.test/bad", links[0])
        self.assertEqual(links[1], "SOON")

    def test_format_rows_is_bengali(self):
        rows = [("status", "200", "OK"),
                ("response time", "0.10s", "OK"),
                ("ssl", "60 days left (CA)", "OK"),
                ("security headers", "missing: x-frame-options", "NOTE"),
                ("security headers", "all present", "OK"),
                ("robots.txt", "found", "OK"),
                ("links (sample of 15)", "none broken", "OK")]
        out = health.format_rows("https://x.test", rows)
        for english in ("Health check", "Verdict", "needs attention",
                        "healthy", "days left", "missing", "all present",
                        "none broken", "found"):
            self.assertNotIn(english, out)
        self.assertIn("\u09b9\u09c7\u09b2\u09a5 \u099a\u09c7\u0995", out)
        self.assertIn("\u09b0\u09be\u09df:", out)
        self.assertIn("https://x.test", out)

    def test_down_and_expiring_cert(self):
        rows = health.check("https://d.test", fetch_fn=fake({}).__class__(
            lambda *a, **k: (0, {}, b"", 1.0)) if False else
            (lambda u, method="GET", timeout=15: (0, {}, b"", 1.0)),
            cert_fn=lambda h: (5, "CA"))
        self.assertEqual(rows[0][2], "URGENT")
        t = {"https://e.test": (200, {}, b"<html></html>")}
        rows = dict((n, v) for n, r, v in health.check(
            "https://e.test", fetch_fn=fake(t), cert_fn=lambda h: (5, "CA")))
        self.assertEqual(rows["ssl"], "URGENT")
        out = health.format_rows("https://e.test", health.check(
            "https://e.test", fetch_fn=fake(t), cert_fn=lambda h: (5, "CA")))
        self.assertIn("\u09a8\u099c\u09b0 \u09a6\u09bf\u09a4\u09c7 \u09b9\u09ac\u09c7", out)

    def test_private_host_refused(self):
        from envoyclaw.assistant.seo import SeoError
        with self.assertRaises(SeoError):
            health.check("http://127.0.0.1:9")


if __name__ == "__main__":
    unittest.main()
