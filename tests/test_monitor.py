import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant.monitor import Monitor
from envoyclaw.assistant import intents, router
from envoyclaw.config import save_config
from envoyclaw.daemon import Daemon
from envoyclaw.providers import ProviderChain

CFG = {"monitor": {"sites": ["a.test", "b.test"], "briefing_time": "08:00"}}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def table(status):
    def f(url, method="GET", timeout=15):
        host = url.split("//")[1].split("/")[0]
        return status.get(host, 200), {}, b"", 0.25
    return f


class MonitorTest(unittest.TestCase):
    def mk(self, status, t=1_800_000_000):
        home = tempfile.mkdtemp()
        clock = Clock(t)
        m = Monitor(home, CFG, fetch=table(status),
                    cert=lambda h: (60, "CA"), now=clock,
                    sleep=lambda s: None)
        return home, m, clock

    def test_down_alert_once_then_reminder_then_recovery(self):
        status = {"a.test": 200, "b.test": 200}
        home, m, clock = self.mk(status)
        self.assertEqual(m.check_all(), [])
        status["b.test"] = 503
        clock.t += 600
        alerts = m.check_all()
        self.assertEqual(len(alerts), 1)
        self.assertIn("b.test", alerts[0])
        self.assertIn("বন্ধ", alerts[0])
        self.assertIn("সার্ভারে error 503", alerts[0])
        clock.t += 600
        self.assertEqual(m.check_all(), [])  # no repeat spam
        clock.t += 3 * 3600
        again = m.check_all()
        self.assertIn("এখনও বন্ধ", again[0])
        status["b.test"] = 200
        clock.t += 600
        back = m.check_all()
        self.assertIn("আবার চালু", back[0])

    def test_single_blip_is_not_alerted(self):
        calls = {"n": 0}

        def flaky(url, method="GET", timeout=15):
            calls["n"] += 1
            return (0 if calls["n"] == 1 else 200), {}, b"", 0.2
        home = tempfile.mkdtemp()
        m = Monitor(home, {"monitor": {"sites": ["a.test"]}}, fetch=flaky,
                    cert=lambda h: (60, "CA"), now=Clock(1_800_000_000),
                    sleep=lambda s: None)
        self.assertEqual(m.check_all(), [])

    def test_403_is_not_an_outage_but_404_home_is(self):
        home, m, clock = self.mk({"a.test": 403, "b.test": 404})
        al = m.check_all()
        self.assertEqual(len(al), 1)
        self.assertIn("b.test", al[0])

    def test_ssl_warning_once_a_day(self):
        home = tempfile.mkdtemp()
        clock = Clock(1_800_000_000)
        m = Monitor(home, {"monitor": {"sites": ["a.test"]}},
                    fetch=table({}), cert=lambda h: (5, "CA"), now=clock,
                    sleep=lambda s: None)
        self.assertIn("SSL", m.check_all()[0])
        clock.t += 600
        self.assertEqual(m.check_all(), [])

    def test_briefing_is_honest_and_summarises(self):
        home, m, clock = self.mk({"a.test": 200, "b.test": 200})
        for _ in range(3):
            m.check_all()
            clock.t += 600
        out = m.briefing(fresh=False)
        self.assertIn("a.test: চালু", out)
        self.assertIn("24 ঘণ্টার আপটাইম 100.0%", out)
        self.assertIn("ভিজিটরের সংখ্যা", out)
        self.assertIn("Search Console: যুক্ত করা নেই", out)
        self.assertIn("সব সাইট ঠিক আছে", out)

    def test_briefing_with_search_console(self):
        class G:
            def sites(self):
                return ["sc-domain:a.test"]

            def query(self, site, dimensions=("query",), days=28, limit=100):
                return [{"keys": ["pnr status"], "clicks": 7,
                         "impressions": 90, "ctr": 0.1, "position": 8.0}]
        home = tempfile.mkdtemp()
        m = Monitor(home, {"monitor": {"sites": ["a.test"]}},
                    fetch=table({}), cert=lambda h: (60, "CA"),
                    now=Clock(1_800_000_000), sleep=lambda s: None, gsc=G())
        out = m.briefing()
        self.assertIn("7 ক্লিক, 90 ইমপ্রেশন", out)
        self.assertIn("pnr status (7)", out)

    def test_briefing_due_once_per_day_at_time(self):
        # 1_800_000_000 = 2027-01-15 08:00 UTC = 13:30 IST
        home, m, clock = self.mk({})
        self.assertTrue(m.briefing_due())
        m.mark_briefing()
        self.assertFalse(m.briefing_due())
        clock.t -= 6 * 3600  # 07:30 IST, before 08:00
        home2, m2, _ = self.mk({}, t=clock.t)
        self.assertFalse(m2.briefing_due())

    def test_add_remove(self):
        home, m, _ = self.mk({})
        self.assertIn("নজরে রাখছি", m.add("c.test"))
        self.assertEqual(len(m.sites()), 3)
        self.assertIn("আর নজরে রাখছি না", m.remove("a.test"))
        self.assertEqual([n for n, _ in m.sites()], ["b.test", "c.test"])
        self.assertIn("সাইটের ঠিকানা মনে হচ্ছে না", m.add("nonsense"))

    def test_state_file_private(self):
        home, m, _ = self.mk({})
        m.check_all()
        self.assertEqual(oct(os.stat(m.path).st_mode & 0o777), "0o600")


class Sent:
    def __init__(self):
        self.out = []

    def __call__(self, text):
        self.out.append(str(text))


class DaemonMonitorTest(unittest.TestCase):
    def test_tick_sends_alert_and_briefing(self):
        home = tempfile.mkdtemp()
        cfg = dict(CFG, default_mode="chat", owner_telegram_ids=[42])
        save_config(home, cfg)
        d = Daemon(home, chain=ProviderChain([]))
        sent = Sent()
        d.notify_owners = sent
        import envoyclaw.assistant.monitor as mm
        orig = mm.health.fetch
        mm.health.fetch = table({"a.test": 500, "b.test": 200})
        orig_cert = mm.health.cert_days_left
        mm.health.cert_days_left = lambda h, port=443, now=None: (60, "CA")
        orig_sleep = time.sleep
        time.sleep = lambda s: None
        try:
            d._monitor_tick(now=1_800_000_000)
        finally:
            mm.health.fetch = orig
            mm.health.cert_days_left = orig_cert
            time.sleep = orig_sleep
        joined = "\n".join(sent.out)
        self.assertIn("সকালের রিপোর্ট", joined)
        self.assertIn("a.test: বন্ধ", joined)


class IntentTest(unittest.TestCase):
    def test_phrases(self):
        H = router.DEFAULT_SITE_HINTS
        self.assertEqual(intents.match("sob site thik ache?", H),
                         "monitor check")
        self.assertEqual(intents.match("morning briefing dao", H),
                         "monitor briefing")
        self.assertEqual(intents.match("monitor x.example.com", H),
                         "monitor add x.example.com")


if __name__ == "__main__":
    unittest.main()
