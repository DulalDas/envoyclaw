import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import evalsuite, selfeval
from envoyclaw.assistant.brain import Brain
from envoyclaw.channels import telegram
from envoyclaw.config import save_config
from envoyclaw.daemon import Daemon
from envoyclaw.learn import Learner
from envoyclaw.learning import LearningStore, looks_like_correction
from envoyclaw.master import Master
from envoyclaw.providers import ProviderChain


class Scripted:
    """Provider whose reply is a function of the prompt."""
    name = "scripted"

    def __init__(self, fn):
        self.fn = fn
        self.prompts = []

    def chat(self, messages, max_tokens=2048):
        text = messages[-1]["content"]
        self.prompts.append(text)
        return self.fn(text)


def home_with(cfg=None):
    tmp = tempfile.TemporaryDirectory()
    save_config(tmp.name, cfg or {"default_mode": "chat"})
    return tmp


class CorrectionTest(unittest.TestCase):
    def test_detects_correction_phrases(self):
        for t in ("no, wrong city", "na eta vul", "Wrong. use kolkata",
                  "ami bolechi hindi te"):
            self.assertTrue(looks_like_correction(t), t)
        for t in ("note this down", "nice work", "research emi rates"):
            self.assertFalse(looks_like_correction(t), t)

    def test_correction_becomes_rule_injected_into_chat(self):
        tmp = home_with()
        chain = ProviderChain([Scripted(
            lambda p: "Always answer in Bengali." if "Write ONE rule" in p
            else "ok reply")])
        b = Brain(tmp.name, chain=chain)
        b.handle("o", "tell me about trains")
        out = b.handle("o", "no, answer in bangla")
        self.assertIn("Rule saved", out)
        self.assertEqual(len(b.learning.rules()), 1)
        b.handle("o", "what is a platform ticket")
        sys_prompt = chain.providers[0].prompts  # last prompt is the user msg
        # the standing rule must reach the model's system prompt
        found = False
        orig = chain.providers[0].chat

        def spy(messages, max_tokens=2048):
            nonlocal found
            if "Always answer in Bengali." in messages[0]["content"]:
                found = True
            return orig(messages, max_tokens)
        chain.providers[0].chat = spy
        b.handle("o", "another question here")
        self.assertTrue(found)
        tmp.cleanup()

    def test_same_correction_twice_is_one_rule(self):
        tmp = home_with()
        st = LearningStore(tmp.name)
        run = {"id": "r1", "request": "x", "reply": "y"}
        a = st.add_correction(run, "use kolkata time")
        b = st.add_correction(run, "use kolkata time")
        self.assertEqual(a[0], b[0])
        self.assertEqual(len(st.rules()), 1)
        self.assertTrue(st.forget_rule(a[0]))
        self.assertEqual(st.rules(), [])
        tmp.cleanup()


class RatingTest(unittest.TestCase):
    def test_thumbs_up_adds_suite_case_and_down_asks_then_saves_rule(self):
        tmp = home_with()
        b = Brain(tmp.name, chain=ProviderChain([Scripted(lambda p: "ans")]))
        out = b.handle("o", "seo koro for pnr")
        self.assertTrue(out.run_id)
        b.learning.db.execute("UPDATE runs SET tools=? WHERE id=?",
                              (json.dumps(["seo"]), out.run_id))
        b.learning.db.commit()
        msg = b.rate("o", out.run_id, 1)
        self.assertIn("regression test", msg)
        self.assertEqual(len(b.suite.cases()), 1)
        out2 = b.handle("o", "second question please")
        ask = b.rate("o", out2.run_id, -1)
        self.assertIn("কী চাইছিলে", ask)
        saved = b.handle("o", "short answer chai, 2 line e")
        self.assertIn("rule রাখা হয়েছে", saved)
        self.assertEqual(len(b.learning.rules()), 1)
        self.assertEqual(b.learning.rating_stats()["down"], 1)
        tmp.cleanup()

    def test_typed_thumbs_rate_last_run(self):
        tmp = home_with()
        b = Brain(tmp.name, chain=ProviderChain([Scripted(lambda p: "ans")]))
        b.handle("o", "hello there friend")
        self.assertIn("Noted", b.handle("o", "\U0001f44d"))
        self.assertEqual(b.learning.rating_stats()["up"], 1)
        tmp.cleanup()


class LessonQualityTest(unittest.TestCase):
    def test_dedupe_score_merge_and_expire(self):
        tmp = home_with()
        st = LearningStore(tmp.name)
        a, new_a = st.add_lesson("Always grep the build log before retrying")
        b, new_b = st.add_lesson("always grep the build log before retrying!")
        self.assertTrue(new_a)
        self.assertFalse(new_b)
        self.assertEqual(a, b)
        bad, _ = st.add_lesson("Delete the cache folder every time")
        st.mark_used("t1", [bad])
        st.settle_task("t1", False)
        st.mark_used("t2", [bad])
        st.settle_task("t2", False)
        res = st.qc()
        self.assertEqual(res["expired"], 1)
        self.assertEqual(res["active"], 1)
        good = st.recall_lessons("grep build log retrying")
        self.assertEqual([g["id"] for g in good], [a])
        tmp.cleanup()

    def test_stale_unused_lesson_expires(self):
        tmp = home_with()
        st = LearningStore(tmp.name)
        st.add_lesson("Some old advice about nginx")
        res = st.qc(now=time.time() + 200 * 86400)
        self.assertEqual(res["expired"], 1)
        tmp.cleanup()

    def test_master_writes_lesson_and_credits_used_ones(self):
        tmp = home_with({})
        chain = ProviderChain([Scripted(lambda p: "Verify permissions before writing output.")])
        learner = Learner(tmp.name, chain=chain)
        lid, _ = learner.store.add_lesson("check the file exists first",
                                          title="make file")
        m = Master(tmp.name, chain=chain)
        tid = m.ledger.add_task("make file", instructions="touch x")
        t = m.ledger.claim_id(tid, "w")
        learner.store.mark_used(tid, [lid])
        m.ledger.submit_result(tid, "done", {"commands": ["true"]})
        m.reverify()
        row = learner.store.db.execute(
            "SELECT helped FROM lessons WHERE id=?", (lid,)).fetchone()
        self.assertEqual(row["helped"], 1)
        self.assertTrue(any("Verify permissions" in l["text"]
                            for l in learner.store.lessons()))
        m.close()
        tmp.cleanup()


class SelfEvalTest(unittest.TestCase):
    def test_invented_number_is_flagged(self):
        note = selfeval.check(None, "emi?", "EMI is 16134 per month",
                              "EMI is 16134, total 580000", use_model=False)
        self.assertIn("580000", note)

    def test_supported_numbers_pass(self):
        self.assertEqual(selfeval.check(
            None, "emi 5 lakh", "EMI is 16,134", "EMI is 16134",
            use_model=False), "")

    def test_model_second_opinion_adds_warning(self):
        chain = ProviderChain([Scripted(
            lambda p: '{"supported": false, "issue": "claims it was saved"}')])
        note = selfeval.check(chain, "q", "some evidence", "answer")
        self.assertIn("claims it was saved", note)
        flagged = selfeval.flag("answer", note)
        self.assertNotIn("Not fully sure", flagged)
        self.assertIn("যাচাই করা যায়নি", flagged)

    def test_model_garbage_is_silent(self):
        chain = ProviderChain([Scripted(lambda p: "lol")])
        self.assertEqual(selfeval.check(chain, "q", "e", "a"), "")


class SuiteTest(unittest.TestCase):
    def test_replay_and_gate(self):
        tmp = home_with()
        st = LearningStore(tmp.name)
        suite = evalsuite.Suite(st)
        suite.add("pnr status seo", ["seo"])
        suite.add("open gotrek.world", ["browse"])
        good = ProviderChain([Scripted(lambda p: json.dumps({"steps": [
            {"tool": "seo" if "seo" in p.split("Message:")[-1] else "browse",
             "arg": "x"}]}))])
        bad = ProviderChain([Scripted(
            lambda p: '{"steps": [{"tool": "research", "arg": "x"}]}')])
        before = evalsuite.replay(suite, good, {})
        after = evalsuite.replay(suite, bad, {})
        self.assertEqual((before["passed"], before["total"]), (2, 2))
        ok, why = evalsuite.gate(before, after)
        self.assertFalse(ok)
        self.assertIn("break", why)
        ok2, _ = evalsuite.gate(before, before)
        self.assertTrue(ok2)
        self.assertIn("FAIL", evalsuite.format_report(after))
        tmp.cleanup()


class TelegramUxTest(unittest.TestCase):
    def test_parse_callback(self):
        upd = {"update_id": 1, "callback_query": {
            "id": "cb1", "from": {"id": 42}, "data": "fb:abc:up",
            "message": {"chat": {"id": 42, "type": "private"}}}}
        self.assertEqual(telegram.parse_callback(upd),
                         (42, 42, "fb:abc:up", "cb1"))
        upd["callback_query"]["message"]["chat"]["type"] = "group"
        self.assertIsNone(telegram.parse_callback(upd))

    def test_typing_stays_alive_until_reply_is_sent(self):
        class C:
            def __init__(self):
                self.n = 0

            def typing(self, chat_id):
                self.n += 1
        c = C()
        with telegram.TypingKeepAlive(c, 1, every=0.05):
            time.sleep(0.32)
            during = c.n
        time.sleep(0.15)
        after = c.n
        self.assertGreaterEqual(during, 4)  # re-sent, not once
        self.assertLessEqual(after - during, 1)  # stops after the reply

    def test_daemon_keeps_typing_while_brain_is_slow(self):
        tmp = home_with({"default_mode": "chat",
                         "owner_telegram_ids": [42]})
        cfg = {"default_mode": "chat", "owner_telegram_ids": [42]}
        slow = Scripted(lambda p: (time.sleep(0.4), "late reply")[1])
        d = Daemon(tmp.name, chain=ProviderChain([slow]))
        events = []

        class C:
            def typing(self, chat_id):
                events.append("typing")

            def send(self, chat_id, text, buttons=None):
                events.append("send")
                self.buttons = buttons
        d.tg = C()
        orig = telegram.TypingKeepAlive.__init__

        def fast(self, client, chat_id, every=4.0):
            orig(self, client, chat_id, every=0.05)
        telegram.TypingKeepAlive.__init__ = fast
        try:
            d.on_telegram(42, 42, "hello slow brain")
        finally:
            telegram.TypingKeepAlive.__init__ = orig
        self.assertGreaterEqual(events.count("typing"), 3)
        self.assertEqual(events[-1], "send")  # typing never after the send
        self.assertTrue(d.tg.buttons)  # thumbs shown under the reply
        tmp.cleanup()

    def test_callback_rates_run(self):
        tmp = home_with({"default_mode": "chat", "owner_telegram_ids": [42]})
        d = Daemon(tmp.name, chain=ProviderChain([Scripted(lambda p: "r")]))
        sent = []

        class C:
            def typing(self, c):
                pass

            def send(self, chat_id, text, buttons=None):
                sent.append((text, buttons))

            def answer_callback(self, i, t=""):
                sent.append(("cb", t))
        d.tg = C()
        d.on_telegram(42, 42, "a question for you")
        data = sent[0][1][0][1]
        d.on_telegram_callback(42, 42, data, "cb9")
        self.assertEqual(d.brain.learning.rating_stats()["up"], 1)
        d.on_telegram_callback(7, 7, data, "cb10")  # stranger: ignored
        self.assertEqual(d.brain.learning.rating_stats()["up"], 1)
        tmp.cleanup()

    def test_daily_qc_runs_once_a_day(self):
        tmp = home_with({})
        d = Daemon(tmp.name, chain=ProviderChain([]))
        self.assertIsNotNone(d._daily_qc(1000000))
        self.assertIsNone(d._daily_qc(1000100))
        self.assertIsNotNone(d._daily_qc(1000000 + 90000))
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
