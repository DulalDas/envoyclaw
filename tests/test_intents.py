import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import intents, router
from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.capabilities import Capability
from envoyclaw.config import save_config
from envoyclaw.providers import ProviderChain

H = router.DEFAULT_SITE_HINTS


class IntentTest(unittest.TestCase):
    def test_phrases(self):
        cases = {
            "amar site gulor list de": "sites",
            "my sites list dekhao": "sites",
            "which sites do you know": "sites",
            "ki obostha bro": "status",
            "kaj gulo ki ki baki": "tasks",
            "scheduled jobs ki ki ache": "jobs",
            "tumi ki ki korte paro": "capabilities",
            "mone rakho: gotrek er color green": "remember gotrek er color "
                                                 "green",
            "amake 20 minute pore chai khete mone koriye dio":
                "remind me in 20 minutes to chai khete",
            "amake 2 ghonta pore call korte mone koriye dao":
                "remind me in 2 hours to call korte",
            "calculatr thik ache?": "health https://calculatr.in",
            "is gotrek.world down": "health gotrek.world",
        }
        for text, want in cases.items():
            self.assertEqual(intents.match(text, H), want, text)

    def test_non_matches_fall_through(self):
        for t in ("calculatr er seo koro", "tumi kemon acho",
                  "annapurna trek cost koto", "pnr status keyword research",
                  "audit gotrek.world", "site gulo seo koro"):
            self.assertIsNone(intents.match(t, H), t)


class Prov:
    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, max_tokens=2048):
        self.seen.append(messages)
        return self.replies.pop(0) if self.replies else "ok"


class BrainIntentTest(unittest.TestCase):
    def mk(self, replies):
        home = tempfile.mkdtemp()
        save_config(home, {"default_mode": "chat",
                           "cpanel_sites": {"milesweb": {}}})
        p = Prov(replies)
        return Brain(home, chain=ProviderChain([p])), p

    def test_site_list_needs_no_model_and_shows_setup(self):
        b, p = self.mk([])
        out = b.handle("o", "amar site gulor list de")
        self.assertIn("gotrek", out)
        self.assertIn("milesweb", out)
        self.assertEqual(p.seen, [])  # instant, no model call

    def test_banglish_reminder_sets_job(self):
        b, p = self.mk([])
        out = b.handle("o", "amake 20 minute pore chai khete mone koriye dio")
        self.assertIn("মনে করিয়ে দেব", out)
        self.assertEqual(p.seen, [])

    def test_health_phrase_runs_health(self):
        b, p = self.mk([])
        got = []
        b.registry.register(Capability("health", "t",
                                       lambda a: got.append(a) or "HEALTHY"))
        out = b.handle("o", "calculatr thik ache?")
        self.assertEqual(got, ["https://calculatr.in"])
        self.assertEqual(out, "HEALTHY")

    def test_router_never_routes_confirm_or_schedule(self):
        steps = router.plan(
            ProviderChain([Prov(['{"steps":[{"tool":"vps","arg":"confirm '
                                 'abc12"},{"tool":"cpanel","arg":"backup m"},'
                                 '{"tool":"vps","arg":"web disk"}]}'])]),
            {}, "x y z", [])
        self.assertEqual(list(steps), [("vps", "web disk")])


if __name__ == "__main__":
    unittest.main()
