import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.learn import Learner, guarded_apply_file
from envoyclaw.providers import ProviderChain, ProviderError


class FakeProvider:
    def __init__(self, name, replies=None, fail=False):
        self.name = name
        self.replies = list(replies or [])
        self.fail = fail

    def chat(self, messages, max_tokens=2048):
        if self.fail:
            raise ProviderError("scripted failure")
        return self.replies.pop(0) if self.replies else ""


class LearnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def test_lesson_uses_model_when_available(self):
        learner = Learner(self.home, chain=ProviderChain(
            [FakeProvider("fake", replies=["Always grep the artifact.\n"])]))
        task = {"title": "write report", "status": "done",
                "result": "report.md created"}
        lesson = learner.record_lesson(task)
        self.assertIn("Always grep the artifact.", lesson)
        self.assertIn("[accepted]", lesson)

    def test_lesson_falls_back_offline(self):
        learner = Learner(self.home, chain=ProviderChain(
            [FakeProvider("down", fail=True)]))
        task = {"title": "flaky task", "status": "failed", "result": ""}
        lesson = learner.record_lesson(task)
        self.assertIn("[FAILED]", lesson)
        self.assertIn("flaky task", lesson)

    def test_lessons_recalled_on_similar_tasks(self):
        learner = Learner(self.home)
        learner.record_lesson({"title": "deploy to vps", "status": "failed",
                               "result": "port 22 blocked"}, use_model=False)
        hits = learner.recall_lessons("vps deploy")
        self.assertTrue(hits)
        self.assertIn("port 22", hits[0])

    def test_proposal_requires_passing_proof(self):
        learner = Learner(self.home)
        pid = learner.propose_skill_change(
            "shell", "---\nname: shell\n---\n# Shell\nBetter guidance.",
            "found a clearer phrasing",
            ["grep -q 'Better guidance' SKILL.md.new"])
        self.assertTrue(learner.review_proposal(pid))
        from envoyclaw.config import save_config
        save_config(self.home, {"auto_apply_skill_changes": False})
        ok, why = learner.apply_proposal(
            pid, os.path.join(self.home, "skills"))
        self.assertFalse(ok)
        self.assertIn("owner", why)  # approval needed when switched off

    def test_bad_proof_blocks_proposal(self):
        learner = Learner(self.home)
        pid = learner.propose_skill_change(
            "shell", "content without the magic words", "worse",
            ["grep -q 'not present' SKILL.md.new"])
        self.assertFalse(learner.review_proposal(pid))
        ok, why = learner.apply_proposal(pid, "/tmp", owner_approved=True)
        self.assertFalse(ok)

    def test_owner_approval_applies(self):
        learner = Learner(self.home)
        pid = learner.propose_skill_change(
            "shell", "---\nname: shell\n---\n# Shell\nBetter guidance.",
            "clearer", ["grep -q 'Better guidance' SKILL.md.new"])
        learner.review_proposal(pid)
        skills_dir = os.path.join(self.home, "skills")
        os.makedirs(os.path.join(skills_dir, "shell"))
        with open(os.path.join(skills_dir, "shell", "SKILL.md"), "w") as f:
            f.write("old body")
        ok, why = learner.apply_proposal(pid, skills_dir,
                                         owner_approved=True)
        self.assertTrue(ok, why)
        with open(os.path.join(skills_dir, "shell", "SKILL.md")) as f:
            self.assertIn("Better guidance", f.read())

    def test_auto_apply_config(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write('{"auto_apply_skill_changes": true}')
        learner = Learner(self.home)
        pid = learner.propose_skill_change(
            "git", "---\nname: git\n---\n# Git\nNew body.",
            "better", ["grep -q 'New body' SKILL.md.new"])
        learner.review_proposal(pid)
        ok, _ = learner.apply_proposal(pid, os.path.join(self.home,
                                                         "skills"))
        self.assertTrue(ok)


class GuardedApplyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.target = os.path.join(self.tmp.name, "code.py")

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_change_lands(self):
        with open(self.target, "w") as f:
            f.write("x = 1\n")
        ok, _ = guarded_apply_file(
            self.target, "x = 2\n",
            {"commands": ["grep -q 'x = 2' code.py"]})
        self.assertTrue(ok)
        with open(self.target) as f:
            self.assertEqual(f.read(), "x = 2\n")

    def test_bad_change_rolls_back(self):
        with open(self.target, "w") as f:
            f.write("x = 1\n")
        ok, report = guarded_apply_file(
            self.target, "def broken(:\n",
            {"commands": ["python3 -m py_compile code.py"]})
        self.assertFalse(ok)
        self.assertIn("rolled back", report)
        with open(self.target) as f:
            self.assertEqual(f.read(), "x = 1\n")  # original restored

    def test_failed_new_file_is_removed(self):
        target = os.path.join(self.tmp.name, "new.py")
        ok, _ = guarded_apply_file(
            target, "garbage",
            {"commands": ["python3 -c 'import new'"]})
        self.assertFalse(ok)
        self.assertFalse(os.path.exists(target))


if __name__ == "__main__":
    unittest.main()
