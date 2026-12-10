import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import pool


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.q = pool.Queue(self.home, workers=10)

    def test_add_claim_finish(self):
        jid = self.q.add("check calculatr.in", "health")
        job = self.q.claim("worker-1")
        self.assertEqual(job["id"], jid)
        self.assertEqual(job["status"], pool.RUNNING)
        self.assertEqual(job["worker"], "worker-1")
        self.q.finish(jid, "up, 0.4s")
        done = self.q.get(jid)
        self.assertEqual(done["status"], pool.DONE)
        self.assertEqual(done["result"], "up, 0.4s")
        self.assertIsNone(self.q.claim("worker-2"))

    def test_a_failed_job_is_retried_once_then_reported(self):
        jid = self.q.add("boom")
        self.q.claim("worker-1")
        self.assertTrue(self.q.fail(jid, "model said no"))
        self.assertEqual(self.q.get(jid)["status"], pool.QUEUED)
        self.q.claim("worker-2")
        self.assertFalse(self.q.fail(jid, "model said no again"))
        job = self.q.get(jid)
        self.assertEqual(job["status"], pool.FAILED)
        self.assertIn("model said no again", job["error"])

    def test_restart_loses_nothing(self):
        jid = self.q.add("long job")
        self.q.claim("worker-1")
        self.assertEqual(self.q.summary()[pool.RUNNING], 1)
        again = pool.Queue(self.home, workers=10)  # a fresh start
        again.recover()
        self.assertEqual(again.get(jid)["status"], pool.QUEUED)

    def test_queue_line_is_bengali(self):
        self.q.add("a")
        self.q.add("b")
        line = self.q.line()
        self.assertIn("সারি:", line)
        self.assertIn("2 অপেক্ষায়", line)

    def test_wait_returns_every_job(self):
        ids = [self.q.add("x"), self.q.add("y")]
        for i in ids:
            self.q.claim("worker-1")
            self.q.finish(i, "ok")
        rows = self.q.wait(ids, timeout=5)
        self.assertEqual([r["id"] for r in rows], ids)
        self.assertTrue(all(r["status"] == pool.DONE for r in rows))


class GovernorTest(unittest.TestCase):
    def test_never_more_than_its_slots_in_flight(self):
        gov = pool.Governor(2)
        seen = []

        def call():
            with gov:
                seen.append(gov.in_flight)
                time.sleep(0.05)

        threads = [threading.Thread(target=call) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertLessEqual(max(seen), 2)
        self.assertEqual(gov.in_flight, 0)


class PoolTest(unittest.TestCase):
    def test_ten_workers_take_jobs_and_one_failure_does_not_block(self):
        home = tempfile.mkdtemp()
        seen = []

        def handler(request):
            seen.append(request)
            if request == "fail":
                raise RuntimeError("deliberate failure")
            return "done " + request

        p = pool.Pool(home, handler, workers=10).start()
        try:
            ids = [p.queue.add("job-%d" % i) for i in range(6)]
            ids.append(p.queue.add("fail"))
            rows = p.queue.wait(ids, timeout=20)
        finally:
            p.stop_all()
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id[ids[-1]]["status"], pool.FAILED)
        self.assertIn("deliberate failure", by_id[ids[-1]]["error"])
        for i in ids[:-1]:
            self.assertEqual(by_id[i]["status"], pool.DONE)
        self.assertEqual(len(seen), 8)  # six jobs + the failed job twice

    def test_ten_workers_are_really_ten(self):
        home = tempfile.mkdtemp()
        p = pool.Pool(home, lambda r: r, workers=10).start()
        try:
            self.assertEqual(p.running(), 10)
        finally:
            p.stop_all()


class SplitJoinTest(unittest.TestCase):
    def test_split_falls_back_to_one_job_on_garbage(self):
        class Bad:
            def chat(self, messages, max_tokens=0):
                return "not json"
        self.assertEqual(pool.split(Bad(), "ki koro"),
                         [("কাজ", "ki koro")])

    def test_split_reads_jobs(self):
        class C:
            def chat(self, messages, max_tokens=0):
                return ('{"jobs": [{"title": "site", "request": "check a"},'
                        ' {"title": "seo", "request": "audit b"}]}')
        self.assertEqual(pool.split(C(), "sob dekho"),
                         [("site", "check a"), ("seo", "audit b")])

    def test_split_makes_one_job_per_named_site(self):
        class One:
            def chat(self, messages, max_tokens=0):
                return ('{"jobs": [{"title": "all", "request": "seo audit"}]}')
        jobs = pool.split(One(), "calculatr.in ar pnrsathi.in ar loadbro.net"
                          " tinta site er SEO audit koro",
                          targets=["calculatr.in", "pnrsathi.in",
                                   "loadbro.net"])
        self.assertEqual([t for t, _ in jobs],
                         ["calculatr.in", "pnrsathi.in", "loadbro.net"])
        self.assertIn("loadbro.net", jobs[2][1])
        self.assertNotIn("calculatr.in", jobs[2][1])

    def test_join_names_the_failure(self):
        class C:
            def chat(self, messages, max_tokens=0):
                return "প্রথম কাজটা হয়েছে, দ্বিতীয়টা ব্যর্থ হয়েছে: model said no।"
        jobs = [{"id": 1, "title": "a", "status": pool.DONE, "result": "ok"},
                {"id": 2, "title": "b", "status": pool.FAILED,
                 "error": "model said no"}]
        out = pool.join(C(), "sob dekho", jobs, style=" Reply in Bengali"
                        " script.")
        self.assertIn("ব্যর্থ", out)


if __name__ == "__main__":
    unittest.main()
