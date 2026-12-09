"""Every monitor and Search Console reply is Bengali.

Hosts, numbers, units and the industry names he already reads in Bengali
(Search Console, SSL, IST, CTR, position) stay literal; everything else
must be Bengali script, so no English sentence can reach him again.
"""

import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import bn, gsc
from envoyclaw.assistant.monitor import Monitor

ALLOWED = ("Search Console", "SSL", "IST", "CTR", "position", "error",
           "docs/search-console-setup.md", ".test", "https://")


def english(text):
    for a in ALLOWED:
        text = text.replace(a, " ")
    return re.findall(r"[A-Za-z]{3,}", text)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def monitor(status, t=1_800_000_000, gsc_client=None):
    home = tempfile.mkdtemp()
    clock = Clock(t)

    def fetch(url, method="GET", timeout=15):
        host = url.split("//")[1].split("/")[0]
        return status.get(host, 200), {}, b"", 0.25

    m = Monitor(home, {"monitor": {"sites": ["a.test", "b.test"]}},
                fetch=fetch, cert=lambda h: (60, "CA"), now=clock,
                sleep=lambda s: None, gsc=gsc_client)
    return m, clock, status


class BengaliReplyTest(unittest.TestCase):
    def test_status_is_bengali(self):
        m, _, _ = monitor({"a.test": 200, "b.test": 200})
        m.check_all()
        out = m.status()
        self.assertIn("নজরে রাখছি", out)
        self.assertEqual(english(out), [], out)

    def test_alerts_are_bengali(self):
        m, clock, st = monitor({"a.test": 200, "b.test": 200})
        m.check_all()
        st["b.test"] = 503
        clock.t += 600
        alerts = m.check_all()
        self.assertEqual(english("\n".join(alerts)), [], alerts)
        st["b.test"] = 200
        clock.t += 600
        back = m.check_all()
        self.assertEqual(english("\n".join(back)), [], back)

    def test_ssl_alert_is_bengali(self):
        home = tempfile.mkdtemp()
        m = Monitor(home, {"monitor": {"sites": ["a.test"]}},
                    fetch=lambda u, method="GET", timeout=15:
                    (200, {}, b"", 0.2),
                    cert=lambda h: (5, "CA"), now=Clock(1_800_000_000),
                    sleep=lambda s: None)
        out = m.check_all()[0]
        self.assertIn("SSL", out)
        self.assertEqual(english(out), [], out)

    def test_briefing_is_bengali(self):
        m, clock, _ = monitor({"a.test": 200, "b.test": 200})
        for _ in range(2):
            m.check_all()
            clock.t += 600
        out = m.briefing(fresh=False)
        self.assertEqual(english(out), [], out)
        self.assertIn("সকালের রিপোর্ট", out)

    def test_add_and_remove_are_bengali(self):
        m, _, _ = monitor({})
        self.assertEqual(english(m.add("c.test")), [], m.add("c.test"))
        self.assertEqual(english(m.add("nonsense")), [])
        self.assertEqual(english(m.remove("a.test")), [])

    def test_search_console_rows_are_bengali(self):
        rows = [{"keys": ["pnr status"], "clicks": 7, "impressions": 90,
                 "ctr": 0.1, "position": 8.0}]
        out = gsc.format_rows("sc-domain:a.test", rows,
                              bn.top_title("query"))
        self.assertIn("7 ক্লিক", out)
        self.assertIn("90 ইমপ্রেশন", out)
        self.assertIn("position 8.0", out)
        self.assertEqual(english(bn.rows_title(bn.top_title("query"),
                                              "a.test")), [])
        self.assertEqual(english(bn.row_line("k", 7, 90, 8.0, 10.0)), [])
        self.assertIn("ডেটা নেই",
                      gsc.format_rows("x", [], bn.top_title("page")))

    def test_duration_and_words_are_bengali(self):
        self.assertEqual(bn.duration(45), "45 সেকেন্ড")
        self.assertEqual(bn.duration(600), "10 মিনিট")
        self.assertIn("ঘণ্টা", bn.duration(7200))
        self.assertEqual(english(bn.all_healthy()), [])
        self.assertEqual(english(bn.visitors_unknown()), [])
        self.assertEqual(english(bn.need_attention(2)), [])
        self.assertEqual(english(bn.sc_not_connected()), [])
        self.assertEqual(english(bn.sc_no_property()), [])


if __name__ == "__main__":
    unittest.main()
