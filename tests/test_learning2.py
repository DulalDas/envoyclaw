import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import autopsy, consolidate
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config
from envoyclaw.learn import Learner
from envoyclaw.learning import LearningStore
from envoyclaw.ledger import Ledger
from envoyclaw.memory import Memory
from envoyclaw.prefs import Prefs, classify_language
from envoyclaw.providers import ProviderChain


class Scripted:
    name = "s"

    def __init__(self, fn):
        self.fn = fn
        self.prompts = []

    def chat(self, messages, max_tokens=2048):
        self.prompts.append(messages[-1]["content"])
        return self.fn(messages)


def home(cfg=None):
    t = tempfile.TemporaryDirectory()
    save_config(t.name, cfg or {"default_mode": "chat"})
    return t


class FtsMemoryTest(unittest.TestCase):
    def test_ranked_search_and_reindex_on_change(self):
        t = home()
        m = Memory(t.name)
        m.remember("people", "Rahul is my accountant in Kolkata")
        m.remember("prefs", "I prefer free tools and open source tools")
        hits = m.search("free open source tools")
        self.assertIn("free tools", hits[0])
        m.remember("prefs", "Rahul prefers email over phone")
        self.assertTrue(any("email" in h for h in m.recall("rahul email")))
        os.remove(os.path.join(m.dir, "people.md"))
        self.assertFalse(any("accountant" in h
                             for h in m.search("accountant kolkata")))
        t.cleanup()

    def test_dedupe_exact_duplicate_lines(self):
        t = home()
        m = Memory(t.name)
        m.remember("notes", "pay rent on the 5th")
        m.remember("notes", "Pay rent on the 5th")
        m.remember("notes", "buy milk")
        self.assertEqual(m.dedupe(), 1)
        self.assertEqual(len(m.recall("pay rent")), 1)
        t.cleanup()


class PrefsTest(unittest.TestCase):
    def test_language_detection(self):
        self.assertEqual(classify_language("ami eta koro"), "banglish")
        self.assertEqual(classify_language("\u0986\u09ae\u09bf \u0995\u09b0\u09ac"), "bengali")
        self.assertEqual(classify_language("please check my site"), "english")

    def test_explicit_preference_and_language_profile(self):
        t = home()
        p = Prefs(LearningStore(t.name))
        p.observe("I prefer free tools over paid ones")
        for _ in range(5):
            p.observe("ami eta koro bhai")
        values = [r["value"] for r in p.list()]
        self.assertTrue(any("free tools" in v for v in values))
        self.assertTrue(any("banglish" in v for v in values))
        prof = open(os.path.join(t.name, "profile.md")).read()
        self.assertIn("free tools", prof)
        pid = [r["id"] for r in p.list() if "free tools" in r["value"]][0]
        self.assertTrue(p.forget(pid))
        self.assertNotIn("free tools", p.block())
        t.cleanup()

    def test_answer_remembered_and_found(self):
        t = home()
        p = Prefs(LearningStore(t.name))
        p.remember_answer("Which site do you mean?", "calculatr.in")
        self.assertEqual(p.known_answer("which site do you mean"),
                         "calculatr.in")
        t.cleanup()


class AskWhenUnsureTest(unittest.TestCase):
    def brain(self):
        t = home()

        def fn(messages):
            text = messages[-1]["content"]
            if "route one message" in text:
                msg = text.split("Message:")[-1]
                if "calculatr.in" in msg:
                    return ('{"steps":[{"tool":"audit",'
                            '"arg":"https://calculatr.in"}]}')
                return '{"steps": [], "ask": "Which site do you mean?"}'
            return "answer"
        chain = ProviderChain([Scripted(fn)])
        b = Brain(t.name, chain=chain)
        from envoyclaw.assistant.capabilities import Capability
        b.registry.register(Capability("audit", "t", lambda a: "AUDIT OK"))
        return t, b

    def test_asks_once_then_uses_answer_and_remembers(self):
        t, b = self.brain()
        q = b.handle("o", "ekta site er check koro")
        self.assertEqual(str(q), "Which site do you mean?")
        out = b.handle("o", "calculatr.in")
        self.assertNotEqual(str(out), "Which site do you mean?")
        self.assertEqual(b.prefs.known_answer("Which site do you mean?"),
                         "calculatr.in")
        # asked before: no second question, the stored answer is used
        out2 = b.handle("o", "ekta site er check koro ar ekbar")
        self.assertNotEqual(str(out2), "Which site do you mean?")
        t.cleanup()


class AutopsyTest(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(autopsy.classify("REFUSED rm -rf /: no")[0],
                         "safety_block")
        self.assertEqual(autopsy.classify("$ x (exit 127)\nfoo: command not found")[0],
                         "missing_tool")
        self.assertEqual(autopsy.classify("HTTP 429 slow down")[0],
                         "rate_limit")
        self.assertEqual(autopsy.classify("all fine?")[0], "unknown")

    def test_failed_task_gets_autopsy_and_lesson_with_cause(self):
        t = home({})
        chain = ProviderChain([Scripted(lambda m: "")])
        ledger = Ledger(os.path.join(t.name, "ledger.db"))
        tid = ledger.add_task("fetch data", instructions="curl x",
                              max_attempts=1)
        ledger.claim_id(tid, "w")
        ledger.reject(tid, "plan failed:\n$ curl x (exit 127)\ncurl: command not found")
        task = ledger.get(tid)
        self.assertEqual(task["status"], "failed")
        ledger.close()
        learner = Learner(t.name, chain=None)
        learner.finish(task)
        self.assertTrue(os.path.exists(
            os.path.join(t.name, "autopsies", tid + ".md")))
        self.assertTrue(any("cause=missing_tool" in l["text"]
                            for l in learner.store.lessons()))
        self.assertEqual(autopsy.list_autopsies(t.name)[0][1], "missing_tool")
        t.cleanup()


class ConsolidateTest(unittest.TestCase):
    def test_journal_and_dedupe_without_model(self):
        t = home({})
        st = LearningStore(t.name)
        st.log_run("o", "seo for pnr", "r", ["seo"])
        st.log_run("o", "audit calculatr", "r", ["audit"])
        Memory(t.name).remember("n", "same line")
        Memory(t.name).remember("n", "same line")
        res = consolidate.run(t.name, st, chain=None)
        self.assertEqual(res["runs"], 2)
        self.assertEqual(res["dupes_removed"], 1)
        self.assertTrue(any("2 request" in h
                            for h in Memory(t.name).recall("request tools")))
        t.cleanup()

    def test_model_summary_used(self):
        t = home({})
        st = LearningStore(t.name)
        st.log_run("o", "seo for pnr", "r", ["seo"])
        chain = ProviderChain([Scripted(lambda m: "- asked about pnr seo")])
        consolidate.run(t.name, st, chain=chain)
        self.assertTrue(Memory(t.name).recall("pnr seo"))
        t.cleanup()


if __name__ == "__main__":
    unittest.main()
