import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import gsc

ENV = {"ENVOYCLAW_GSC_CLIENT_ID": "i", "ENVOYCLAW_GSC_CLIENT_SECRET": "s",
       "ENVOYCLAW_GSC_REFRESH_TOKEN": "r"}


class GscTest(unittest.TestCase):
    def test_not_configured(self):
        self.assertFalse(gsc.configured({}))
        with self.assertRaises(gsc.GscError):
            gsc.Gsc(env={}, http=lambda *a, **k: {}).sites()

    def test_flow_and_row_shape(self):
        calls = []

        def http(url, data=None, headers=None):
            calls.append(url)
            if url == gsc.TOKEN_URL:
                self.assertIn(b"refresh_token=r", data)
                return {"access_token": "T"}
            self.assertEqual(headers["Authorization"], "Bearer T")
            if url.endswith("/sites"):
                return {"siteEntry": [{"siteUrl": "sc-domain:a.test"}]}
            self.assertIn("sc-domain%3Aa.test", url)
            return {"rows": [{"keys": ["q"], "clicks": 2.0,
                              "impressions": 50, "ctr": .04,
                              "position": 9.5}]}
        g = gsc.Gsc(env=ENV, http=http)
        self.assertEqual(g.sites(), ["sc-domain:a.test"])
        rows = g.query("sc-domain:a.test")
        self.assertEqual(rows[0]["clicks"], 2)
        self.assertEqual(len(gsc.opportunities(rows)), 1)
        self.assertEqual(calls.count(gsc.TOKEN_URL), 1)  # token cached

    def test_expired_token_message(self):
        def boom(req, timeout=0):
            raise urllib.error.HTTPError(gsc.TOKEN_URL, 400, "x", {}, None)
        orig = gsc.urllib.request.urlopen
        gsc.urllib.request.urlopen = boom
        try:
            with self.assertRaises(gsc.GscError) as c:
                gsc.Gsc(env=ENV).sites()
        finally:
            gsc.urllib.request.urlopen = orig
        self.assertIn("7 days", str(c.exception))

    def test_resolve(self):
        self.assertEqual(gsc.resolve_site(["sc-domain:calculatr.in"],
                                          "calculatr"),
                         "sc-domain:calculatr.in")


if __name__ == "__main__":
    unittest.main()


class TokenHelperTest(unittest.TestCase):
    def test_extract_code(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                        "scripts"))
        import gsc_token
        self.assertEqual(gsc_token.extract_code(
            "http://127.0.0.1:8765/?code=4%2Fabc&scope=x"), "4/abc")
        self.assertEqual(gsc_token.extract_code(" 4/abc "), "4/abc")
        self.assertIn("redirect_uri=http%3A%2F%2F127.0.0.1%3A8765",
                      gsc_token.auth_url("cid", gsc_token.MANUAL_REDIRECT))
