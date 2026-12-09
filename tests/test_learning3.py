import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import autoskill, evalsuite, review, routing, suggest, tuning
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config
from envoyclaw.daemon import Daemon
from envoyclaw.learn import Learner
from envoyclaw.learning import LearningStore
from envoyclaw.ledger import Ledger
from envoyclaw.providers import ProviderChain, ProviderError
from envoyclaw.scheduler import Scheduler


class P:
    def __init__(self, name, fn):
        self.name = name
        self.fn = fn
        self.calls = 0

    def chat(self, messages, max_tokens=2048):
        self.calls += 1
        return self.fn(messages[-1]["content"])


def boom(_):
    raise ProviderError("p: HTTP 429")


def home(cfg=None):
    t = tempfile.TemporaryDirectory()
    save_config(t.name, cfg or {"default_mode": "chat"})
    return t


class RoutingTest(unittest.TestCase):
    def test_failing_provider_moves_back_and_429_cools_down(self):
        t = home()
        st = routing.ProviderStats(LearningStore(t.name))
        a, b = P("a", boom), P("b", lambda p: "ok")
        chain = ProviderChain([a, b])
        chain.stats = st
        for _ in range(6):
            chain.chat([{"role": "user", "content": "x"}], kind="router")
        # a failed every time; b answered. Next call goes to b first.
        a.calls = b.calls = 0
        chain.chat([{"role": "user", "content": "x"}], kind="router")
        self.assertEqual((a.calls, b.calls), (0, 1))
        self.assertTrue(st.cooling("a"))
        t.cleanup()

    def test_untried_chain_keeps_configured_order(self):
        t = home()
        st = routing.ProviderStats(LearningStore(t.name))
        a, b = P("a", lambda p: "A"), P("b", lambda p: "B")
        chain = ProviderChain([a, b])
        chain.stats = st
        self.assertEqual(chain.chat([{"role": "user", "content": "x"}]), "A")
        t.cleanup()

    def test_quota_limit_warning_and_usage(self):
        t = home()
        st = routing.ProviderStats(LearningStore(t.name), {"a": 10})
        for _ in range(8):
            st.record("a", "x", True, 10)
        self.assertEqual(st.warnings(), [("a", 8, 10)])
        self.assertFalse(st.cooling("a"))
        for _ in range(2):
            st.record("a", "x", True, 10)
        self.assertTrue(st.cooling("a"))
        self.assertIn("of 10", routing.format_usage(st.usage()))
        t.cleanup()

    def test_from_config_attaches_stats(self):
        t = home()
        chain = ProviderChain.from_config(
            [{"name": "g", "base_url": "http://x", "model": "m",
              "daily_limit": 5}], home=t.name)
        self.assertEqual(chain.stats.limits, {"g": 5})
        t.cleanup()


class TuningTest(unittest.TestCase):
    def setUp(self):
        self.t = home()
        self.store = LearningStore(self.t.name)
        self.suite = evalsuite.Suite(self.store)
        run = self.store.log_run("o", "emi calculate koro", "bad", ["research"])
        self.store.rate(run, -1)

    def tearDown(self):
        self.t.cleanup()

    def chain(self, hint_reply, router_fn):
        def fn(prompt):
            if "tune the routing prompt" in prompt:
                return hint_reply
            return router_fn(prompt)
        return ProviderChain([P("m", fn)])

    def test_propose_tests_and_needs_approval(self):
        self.suite.add("emi calculate koro", ["operate"])
        # router picks operate only when the hint is present
        chain = self.chain(
            "- emi questions: use operate on calculatr.in",
            lambda p: json.dumps({"steps": [{"tool": "operate" if
                                             "emi questions" in p else
                                             "research", "arg": "x"}]}))
        meta = tuning.propose(self.t.name, self.store, self.suite, chain, {})
        self.assertEqual(meta["status"], "proof_passed")
        ok, why = tuning.apply(self.t.name, meta["id"])
        self.assertFalse(ok)
        self.assertEqual(why, "awaiting owner approval")
        self.assertEqual(tuning.load_hints(self.t.name), "")
        ok, _ = tuning.apply(self.t.name, meta["id"], owner_approved=True)
        self.assertTrue(ok)
        self.assertIn("emi questions", tuning.load_hints(self.t.name))
        self.assertTrue(tuning.revert(self.t.name))
        self.assertEqual(tuning.load_hints(self.t.name), "")

    def test_hint_that_breaks_a_passing_case_is_blocked(self):
        self.suite.add("emi calculate koro", ["research"])
        chain = self.chain(
            "- always use browse",
            lambda p: json.dumps({"steps": [{"tool": "browse" if
                                             "always use browse" in p else
                                             "research", "arg": "x"}]}))
        meta = tuning.propose(self.t.name, self.store, self.suite, chain, {})
        self.assertEqual(meta["status"], "proof_failed")
        ok, why = tuning.apply(self.t.name, meta["id"], owner_approved=True)
        self.assertFalse(ok)
        self.assertEqual(tuning.load_hints(self.t.name), "")

    def test_brain_uses_applied_hints_in_router_prompt(self):
        meta = {"id": "abc123", "created": 0, "added": ["- use operate"],
                "merged": "- use operate", "old": "", "status":
                "proof_passed", "proof": "ok", "tested_cases": 0}
        tuning._save(self.t.name, meta)
        seen = []

        def fn(prompt):
            seen.append(prompt)
            return '{"steps": []}'
        b = Brain(self.t.name, chain=ProviderChain([P("m", fn)]))
        self.assertIn("tune প্রয়োগ হয়েছে", b.handle("o", "approve tuning abc123"))
        b.handle("o", "please look at my emi page now")
        self.assertTrue(any("- use operate" in p for p in seen))


class AutoSkillTest(unittest.TestCase):
    def test_three_similar_done_tasks_make_one_proposal(self):
        t = home({"auto_apply_skill_changes": False})
        ledger = Ledger(os.path.join(t.name, "ledger.db"))
        for i in range(3):
            tid = ledger.add_task("backup website files %d" % i)
            ledger.claim_id(tid, "w")
            ledger.submit_result(tid, "ok", {"commands": ["true"]})
            ledger._event(tid, "worklog", "$ tar czf b.tgz site (exit 0)\nx")
            ledger.accept(tid)
        learner = Learner(t.name, chain=None)
        made = autoskill.scan(t.name, ledger, learner, None)
        self.assertEqual(len(made), 1)
        meta = learner.proposals()[0]
        self.assertEqual(meta["status"], "awaiting_owner")
        body = open(os.path.join(learner.proposals_dir, made[0],
                                 "SKILL.md.new")).read()
        self.assertIn("tar czf b.tgz site", body)
        self.assertEqual(autoskill.scan(t.name, ledger, learner, None), [])
        ok, why = learner.apply_proposal(made[0], os.path.join(t.name,
                                                               "skills"))
        self.assertFalse(ok)  # still needs the owner
        self.assertEqual(why, "awaiting owner approval")
        ledger.close()
        t.cleanup()


class SuggestTest(unittest.TestCase):
    def runs(self, store, n, gap_days, now):
        for i in range(n):
            rid = store.log_run("o", "seo audit calculatr.in", "r", ["audit"])
            store.db.execute("UPDATE runs SET ts=? WHERE id=?",
                             (now - (n - i) * gap_days * 86400, rid))
        store.db.commit()

    def test_offer_once_yes_creates_job_no_never_again(self):
        t = home()
        store = LearningStore(t.name)
        now = time.time()
        self.runs(store, 4, 7, now)
        offer = suggest.next_offer(store, now)
        self.assertIn("every", offer["text"])
        self.assertIsNone(suggest.next_offer(store, now + 60))  # 1 per day
        sched = Scheduler(t.name)
        self.assertIsNone(suggest.answer(store, sched, "what is the time"))
        reply = suggest.answer(store, sched, "haa koro")
        self.assertIn("Done", reply)
        jobs = sched.list_jobs()
        self.assertTrue(jobs[0]["prompt"].startswith("RUN: seo audit"))
        sched.close()
        self.assertIsNone(suggest.next_offer(store, now + 3 * 86400))
        t.cleanup()

    def test_decline_is_remembered(self):
        t = home()
        store = LearningStore(t.name)
        now = time.time()
        self.runs(store, 4, 7, now)
        suggest.next_offer(store, now)
        sched = Scheduler(t.name)
        self.assertIn("not suggest", suggest.answer(store, sched, "na"))
        self.assertEqual(sched.list_jobs(), [])
        sched.close()
        self.assertIsNone(suggest.next_offer(store, now + 5 * 86400))
        t.cleanup()

    def test_irregular_habit_not_offered(self):
        t = home()
        store = LearningStore(t.name)
        now = time.time()
        self.runs(store, 3, 3, now)  # every 3 days: neither daily nor weekly
        self.assertIsNone(suggest.next_offer(store, now))
        t.cleanup()


class ReviewTest(unittest.TestCase):
    def test_review_text_and_schedule(self):
        t = home({})
        store = LearningStore(t.name)
        rid = store.log_run("o", "q", "a", ["seo"])
        store.rate(rid, 1)
        text = review.build(t.name, store)
        self.assertIn("1 request", text)
        self.assertIn("1 up", text)
        self.assertIn("Nothing waiting", text)
        now = time.time()
        self.assertFalse(review.due(t.name, now))  # first call starts clock
        self.assertFalse(review.due(t.name, now + 3 * 86400))
        self.assertTrue(review.due(t.name, now + 8 * 86400))
        t.cleanup()

    def test_daemon_sends_weekly_review_and_runs_scheduled_habits(self):
        t = home({"default_mode": "chat", "owner_telegram_ids": [42]})
        d = Daemon(t.name, chain=ProviderChain([P("m", lambda p: "reply")]))
        sent = []
        d.notify_owners = lambda text: sent.append(str(text))
        now = time.time()
        d._periodic(now)
        self.assertEqual(sent, [])
        d._periodic(now + 8 * 86400)
        self.assertTrue(any(s.startswith("Weekly review") for s in sent))
        sched = Scheduler(t.name)
        sched.add_once("x", now - 5, "RUN: hello there my friend")
        sched.close()
        sent.clear()
        d.tick(now)
        self.assertTrue(any("reply" in s for s in sent))
        t.cleanup()


if __name__ == "__main__":
    unittest.main()
