import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import pool
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config
from envoyclaw.providers import Provider, ProviderChain


class Scripted(Provider):
    def __init__(self, fn):
        Provider.__init__(self, "scripted", "https://x.test", "m")
        self.fn = fn

    def chat(self, messages, max_tokens=2048):
        return self.fn(messages)


def brain(fn, cfg=None):
    home = tempfile.mkdtemp()
    save_config(home, cfg or {"default_mode": "chat"})
    return Brain(home, chain=ProviderChain([Scripted(fn)])), home


def team_model(messages):
    text = messages[-1]["content"]
    if '"jobs"' in text:
        return ('{"jobs": [{"title": "ek", "request": "do a"},'
                ' {"title": "dui", "request": "do b"}]}')
    if "workers ran" in text:
        return "দুটো কাজই শেষ হয়েছে।"
    return "ok"


class BossTeamTest(unittest.TestCase):
    def test_team_splits_runs_and_joins_in_bengali(self):
        b, home = brain(team_model)
        try:
            b._job_answer = lambda req: "done " + req
            out = str(b._team("dui kaj koro"))
            self.assertIn("শেষ", out)
            self.assertEqual(b._pool_obj.queue.summary()[pool.DONE], 2)
            self.assertEqual(b._pool_obj.running(), 10)
        finally:
            b._pool_obj.stop_all()

    def test_queue_command_is_bengali(self):
        b, home = brain(lambda m: "ok")
        try:
            self.assertIn("সারি:", str(b.handle("o", "queue")))
        finally:
            b._pool_obj.stop_all()

    def test_a_failed_job_is_named_in_the_answer(self):
        def model(messages):
            text = messages[-1]["content"]
            if '"jobs"' in text:
                return ('{"jobs": [{"title": "ek", "request": "good"},'
                        ' {"title": "dui", "request": "bad"}]}')
            if "workers ran" in text:
                self.assertIn("FAILED", text)
                return "একটা কাজ হয়েছে, একটা ব্যর্থ হয়েছে।"
            return "ok"

        b, home = brain(model)
        try:
            def job(req):
                if req == "bad":
                    raise RuntimeError("deliberate failure")
                return "fine"
            b._job_answer = job
            out = str(b._team("dui kaj"))
            self.assertIn("ব্যর্থ", out)
            self.assertEqual(b._pool_obj.queue.summary()[pool.FAILED], 1)
        finally:
            b._pool_obj.stop_all()

    def test_one_message_is_split_only_once(self):
        splits = []

        def model(messages):
            text = messages[-1]["content"]
            if '"jobs"' in text:
                splits.append(1)
                return '{"jobs": [{"title": "ek", "request": "do a"}]}'
            return "\u09a0\u09bf\u0995 \u0986\u099b\u09c7\u0964"

        b, home = brain(model)
        try:
            b._job_answer = lambda req: "fine"
            b._msg_id = 7
            b._team("kaj koro")
            again = str(b._team("kaj koro"))
            self.assertEqual(len(splits), 1)
            self.assertIn("\u098f\u0995\u09ac\u09be\u09b0\u0987", again)
        finally:
            b._pool_obj.stop_all()

    def test_a_plain_job_reaches_a_real_tool(self):
        b, home = brain(lambda m: '{"steps": []}')
        steps = b._job_fallback("SEO audit for https://calculatr.in")
        self.assertEqual([tuple(x) for x in steps],
                         [("audit", "https://calculatr.in")])
        steps = b._job_fallback("loadbro.net er speed dekho")
        self.assertEqual([tuple(x) for x in steps], [("health", "loadbro.net")])
        self.assertIsNone(b._job_fallback("kemon acho bhai"))

    def test_a_multi_part_request_splits_with_no_keyword(self):
        b, home = brain(team_model)
        try:
            b._job_answer = lambda req: "done " + req
            out = str(b.handle("o", "calculatr.in ar pnrsathi.in dutor SEO"
                                    " audit koro ek shathe"))
            self.assertIsNotNone(b._pool_obj)
            self.assertEqual(b._pool_obj.queue.summary()[pool.DONE], 2)
            self.assertIn("\u09b6\u09c7\u09b7", out)  # শেষ
        finally:
            if b._pool_obj is not None:
                b._pool_obj.stop_all()

    def test_a_simple_question_never_splits(self):
        b, home = brain(lambda m: "\u09b2\u09cb\u09a1\u09ac\u09cd\u09b0\u09cb "
                                  "\u09e7\u09ea \u09a8\u09ae\u09cd\u09ac\u09b0\u09c7")
        try:
            b.handle("o", "loadbro.net er ranking kemon?")
            self.assertIsNone(b._pool_obj)
        finally:
            if b._pool_obj is not None:
                b._pool_obj.stop_all()

    def test_boss_asks_when_there_is_no_request(self):
        b, home = brain(lambda m: "ok")
        try:
            self.assertIn("কী কাজ", str(b._team("  ")))
        finally:
            if b._pool_obj is not None:
                b._pool_obj.stop_all()


if __name__ == "__main__":
    unittest.main()
