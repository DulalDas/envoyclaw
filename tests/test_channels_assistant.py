import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant.brain import Brain, is_owner
from envoyclaw.assistant.reminders import parse_reminder
from envoyclaw.assistant.research import parse_results
from envoyclaw.channels.webhook import (parse_cloud_payload,
                                        parse_waha_payload,
                                        verify_cloud_challenge)
from envoyclaw.providers import ProviderChain


class FakeProvider:
    def __init__(self, name, replies=None):
        self.name = name
        self.replies = list(replies or [])

    def chat(self, messages, max_tokens=2048):
        return self.replies.pop(0) if self.replies else ""


DDG_FIXTURE = """
<html><body>
<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage">Example Page</a>
<div><a class="result__snippet">A useful snippet about examples.</a></div>
<a class="result__a" href="https://direct.example.org/x">Direct Link</a>
<div><a class="result__snippet">Second snippet here.</a></div>
</body></html>
"""


class ReminderParseTest(unittest.TestCase):
    NOW = time.mktime((2026, 12, 3, 10, 0, 0, 0, 0, -1))  # 10:00 local

    def test_in_minutes(self):
        run_at, note = parse_reminder("remind me in 20 minutes to check "
                                      "the oven", now=self.NOW)
        self.assertAlmostEqual(run_at, self.NOW + 1200, delta=1)
        self.assertEqual(note, "check the oven")

    def test_at_time_pm(self):
        run_at, note = parse_reminder("remind me at 6pm to call rahim",
                                      now=self.NOW)
        tm = time.localtime(run_at)
        self.assertEqual((tm.tm_hour, tm.tm_min), (18, 0))
        self.assertEqual(note, "call rahim")

    def test_past_time_rolls_to_tomorrow(self):
        run_at, note = parse_reminder("remind me at 8am to stretch",
                                      now=self.NOW)
        tm = time.localtime(run_at)
        self.assertEqual((tm.tm_mday, tm.tm_hour), (4, 8))  # next day

    def test_tomorrow_default_time(self):
        run_at, note = parse_reminder("remind me tomorrow to pay rent",
                                      now=self.NOW)
        tm = time.localtime(run_at)
        self.assertEqual((tm.tm_mday, tm.tm_hour), (4, 9))

    def test_on_date(self):
        run_at, note = parse_reminder(
            "remind me on 2026-12-25 at 10:00 to call family", now=self.NOW)
        tm = time.localtime(run_at)
        self.assertEqual((tm.tm_mon, tm.tm_mday, tm.tm_hour), (12, 25, 10))

    def test_refuses_past_and_gibberish(self):
        run_at, reason = parse_reminder("remind me on 2020-01-01 to x",
                                        now=self.NOW)
        self.assertIsNone(run_at)
        self.assertIn("past", reason)
        run_at, reason = parse_reminder("remind me whenever to y",
                                        now=self.NOW)
        self.assertIsNone(run_at)
        self.assertIn("could not understand", reason)

    def test_missing_note_refused(self):
        run_at, reason = parse_reminder("remind me in 5 minutes",
                                        now=self.NOW)
        self.assertIsNone(run_at)


class ResearchParseTest(unittest.TestCase):
    def test_parses_fixture(self):
        results = parse_results(DDG_FIXTURE)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["url"], "https://example.com/page")
        self.assertEqual(results[0]["title"], "Example Page")
        self.assertIn("snippet", results[0]["snippet"])
        self.assertEqual(results[1]["url"], "https://direct.example.org/x")


class WebhookParseTest(unittest.TestCase):
    def test_cloud_payload(self):
        payload = {"entry": [{"changes": [{"value": {"messages": [
            {"from": "911234567890", "type": "text",
             "text": {"body": "status"}},
            {"from": "911234567890", "type": "image"}]}}]}]}
        msgs = parse_cloud_payload(payload)
        self.assertEqual(msgs, [("911234567890", "status"),
                                ("911234567890", "[image message]")])

    def test_waha_payload_ignores_own(self):
        payload = {"event": "message", "payload": {
            "from": "911234567890@c.us", "body": "hello", "fromMe": False}}
        self.assertEqual(parse_waha_payload(payload),
                         [("911234567890", "hello")])
        own = {"event": "message", "payload": {
            "from": "911234567890@c.us", "body": "me", "fromMe": True}}
        self.assertEqual(parse_waha_payload(own), [])
        other = {"event": "session.status", "payload": {}}
        self.assertEqual(parse_waha_payload(other), [])

    def test_verify_challenge(self):
        params = {"hub.mode": "subscribe", "hub.verify_token": "tok123",
                  "hub.challenge": "42"}
        self.assertEqual(verify_cloud_challenge(params, "tok123"), "42")
        self.assertIsNone(verify_cloud_challenge(params, "wrong"))


class BrainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write('{"owner_numbers": ["+911234567890"]}')

    def tearDown(self):
        self.tmp.cleanup()

    def test_remember_and_recall(self):
        brain = Brain(self.home)
        self.assertEqual(brain.handle("o", "remember prefs: likes free "
                                      "options"), "Noted.")
        out = brain.handle("o", "what do you remember about free options")
        self.assertIn("free options", out)

    def test_reminder_via_brain(self):
        brain = Brain(self.home)
        out = brain.handle("o", "remind me in 30 minutes to drink water")
        self.assertIn("Reminder set", out)
        out = brain.handle("o", "jobs")
        self.assertIn("drink water", out)

    def test_goal_creates_tasks(self):
        reply = ('[{"title": "do the thing", "instructions": "x",'
                 ' "depends_on": []}]')
        brain = Brain(self.home, chain=ProviderChain(
            [FakeProvider("fake", replies=[reply])]))
        # No real worker process: it would race the status call below
        # (on a fast runner it fails and finishes before status runs).
        from unittest import mock
        with mock.patch("envoyclaw.master.subprocess.Popen"):
            out = brain.handle("o", "clean up my downloads folder")
        self.assertIn("Planned 1 task", out)
        out = brain.handle("o", "status")
        self.assertIn("pending 1", out)

    def test_owner_allowlist(self):
        from envoyclaw.config import load_config
        cfg = load_config(self.home)
        self.assertTrue(is_owner(cfg, "911234567890"))
        self.assertTrue(is_owner(cfg, "+911234567890"))
        self.assertFalse(is_owner(cfg, "+10000000000"))


if __name__ == "__main__":
    unittest.main()
