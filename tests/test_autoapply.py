import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import autoskill, review
from envoyclaw.config import load_config, save_config
from envoyclaw.learn import Learner
from envoyclaw.learning import LearningStore
from envoyclaw.ledger import Ledger


class AutoApplyTest(unittest.TestCase):
    def test_defaults_are_on(self):
        t = tempfile.TemporaryDirectory()
        save_config(t.name, {"default_mode": "chat"})
        cfg = load_config(t.name)
        self.assertTrue(cfg["auto_apply_skill_changes"])
        self.assertTrue(cfg["auto_apply_tuning"])

    def test_auto_skill_applies_and_is_logged(self):
        t = tempfile.TemporaryDirectory()
        save_config(t.name, {"default_mode": "chat"})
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
        self.assertEqual(learner.proposals()[0]["status"], "applied")
        skills = os.path.join(t.name, "skills")
        self.assertTrue(os.path.isdir(skills) and os.listdir(skills))
        ch = learner.store.changes(0)
        self.assertEqual(len(ch), 1)

    def test_changes_log_roundtrip(self):
        t = tempfile.TemporaryDirectory()
        s = LearningStore(os.path.join(t.name, "l.db")) \
            if False else LearningStore(t.name)
        s.log_change("tuning", "abc", "hint added")
        self.assertEqual(len(s.changes(0)), 1)


if __name__ == "__main__":
    unittest.main()
