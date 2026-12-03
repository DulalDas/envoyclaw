import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.ledger import (CANCELLED, DONE, FAILED, PENDING, RUNNING,
                              VERIFYING, Ledger)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "ledger.db")
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def test_add_and_claim(self):
        t1 = self.ledger.add_task("first", priority=1)
        t2 = self.ledger.add_task("second", priority=5)
        claimed = self.ledger.claim("worker-1")
        self.assertEqual(claimed["id"], t2)  # higher priority first
        self.assertEqual(claimed["status"], RUNNING)
        claimed = self.ledger.claim("worker-1")
        self.assertEqual(claimed["id"], t1)
        self.assertIsNone(self.ledger.claim("worker-2"))

    def test_dependencies_gate_claiming(self):
        t1 = self.ledger.add_task("base")
        t2 = self.ledger.add_task("needs base", depends_on=[t1])
        claimed = self.ledger.claim("w")
        self.assertEqual(claimed["id"], t1)
        self.assertIsNone(self.ledger.claim("w"))  # t2 still blocked
        blocked = self.ledger.blocked()
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0][0]["id"], t2)
        self.ledger.submit_result(t1, "ok", {"commands": []})
        self.ledger.accept(t1)
        claimed = self.ledger.claim("w")
        self.assertEqual(claimed["id"], t2)

    def test_proof_flow_accept(self):
        t = self.ledger.add_task("build thing")
        self.ledger.claim("w")
        ok = self.ledger.submit_result(t, "built",
                                       {"commands": ["make test"]})
        self.assertTrue(ok)
        self.assertEqual(self.ledger.get(t)["status"], VERIFYING)
        self.assertTrue(self.ledger.accept(t))
        self.assertEqual(self.ledger.get(t)["status"], DONE)

    def test_reject_retries_then_fails(self):
        t = self.ledger.add_task("flaky", max_attempts=2)
        self.ledger.claim("w")
        self.ledger.submit_result(t, "bad", {"commands": []})
        self.ledger.reject(t, "proof failed")
        task = self.ledger.get(t)
        self.assertEqual(task["status"], PENDING)  # one attempt left
        self.ledger.claim("w")
        self.ledger.submit_result(t, "bad again", {"commands": []})
        self.ledger.reject(t, "proof failed again")
        self.assertEqual(self.ledger.get(t)["status"], FAILED)

    def test_recover_returns_expired_leases(self):
        t = self.ledger.add_task("dies mid-run")
        self.ledger.claim("w", lease_seconds=0)  # already expired
        time.sleep(0.01)
        n = self.ledger.recover()
        self.assertEqual(n, 1)
        self.assertEqual(self.ledger.get(t)["status"], PENDING)

    def test_recover_keeps_verifying_for_reproof(self):
        t = self.ledger.add_task("mid-verify")
        self.ledger.claim("w")
        self.ledger.submit_result(t, "done?", {"commands": ["true"]})
        self.ledger.recover()
        self.assertEqual(self.ledger.get(t)["status"], VERIFYING)

    def test_cancel_terminal_only(self):
        t = self.ledger.add_task("cancel me")
        self.assertTrue(self.ledger.cancel(t, "owner said no"))
        self.assertEqual(self.ledger.get(t)["status"], CANCELLED)
        self.assertFalse(self.ledger.cancel(t))  # already terminal

    def test_survives_reopen(self):
        t = self.ledger.add_task("persist me")
        self.ledger.close()
        self.ledger = Ledger(self.db_path)
        self.assertEqual(self.ledger.get(t)["title"], "persist me")
        self.assertEqual(self.ledger.summary()[PENDING], 1)

    def test_events_recorded(self):
        t = self.ledger.add_task("audit trail")
        self.ledger.claim("w")
        events = self.ledger.events(t)
        kinds = [e["kind"] for e in events]
        self.assertIn("created", kinds)
        self.assertIn("claimed", kinds)


if __name__ == "__main__":
    unittest.main()
