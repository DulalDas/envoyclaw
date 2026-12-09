import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.memory import Memory
from envoyclaw.scheduler import Scheduler, cron_matches
from envoyclaw.skills import load_skills, parse_skill_md, prompt_section

REPO_SKILLS = os.path.join(os.path.dirname(__file__), "..", "skills")


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = Memory(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_remember_and_recall(self):
        self.mem.remember("preferences", "Likes free options over paid ones")
        self.mem.remember("people", "Brother works in Kolkata")
        hits = self.mem.recall("free options")
        self.assertEqual(len(hits), 1)
        self.assertIn("free options", hits[0].lower())

    def test_recall_ranks_by_term_overlap(self):
        self.mem.remember("a", "python sqlite ledger")
        self.mem.remember("b", "python")
        hits = self.mem.recall("python sqlite")
        self.assertIn("python sqlite ledger", hits[0])

    def test_topics_listed(self):
        self.mem.remember("projects", "EnvoyClaw repo")
        self.assertIn("projects", self.mem.topics())


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched = Scheduler(self.tmp.name)

    def tearDown(self):
        self.sched.close()
        self.tmp.cleanup()

    def test_cron_matching(self):
        tm = time.struct_time((2026, 12, 3, 9, 30, 3, 3, 337, -1))
        self.assertTrue(cron_matches("30 9 * * *", tm))
        self.assertTrue(cron_matches("*/15 * * * *", tm))
        self.assertFalse(cron_matches("31 9 * * *", tm))
        self.assertFalse(cron_matches("* * * * 0", tm))  # tm is Thursday
        with self.assertRaises(ValueError):
            cron_matches("bad expr", tm)

    def test_once_fires_and_is_removed(self):
        self.sched.add_once("reminder", time.time() - 1, "call mom")
        due = self.sched.due()
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["prompt"], "call mom")
        self.assertEqual(self.sched.due(), [])  # fired once only

    def test_cron_fires_once_per_match(self):
        now = time.time()
        tm = time.localtime(now)
        expr = "%d %d * * *" % (tm.tm_min, tm.tm_hour)
        job_id = self.sched.add_cron("hourly", expr, "tick")
        # Simulate the scheduler having ticked a minute before the match.
        self.sched.db.execute("UPDATE jobs SET last_check=? WHERE id=?",
                              (now - 61, job_id))
        self.sched.db.commit()
        due = self.sched.due(now)
        self.assertEqual([j["id"] for j in due], [job_id])
        self.assertEqual(self.sched.due(now), [])  # same minute: no refire

    def test_cron_catches_up_after_downtime(self):
        now = time.time()
        past = now - 3700  # over an hour ago
        tm_past = time.localtime(past + 60)
        expr = "%d %d * * *" % (tm_past.tm_min, tm_past.tm_hour)
        job_id = self.sched.add_cron("missed", expr, "catch up")
        # Simulate the scheduler having been down since before the match.
        self.sched.db.execute("UPDATE jobs SET last_check=? WHERE id=?",
                              (past, job_id))
        self.sched.db.commit()
        due = self.sched.due(now)
        self.assertEqual([j["id"] for j in due], [job_id])

    def test_heartbeat_respects_interval_and_condition(self):
        job_id = self.sched.add_heartbeat(
            "check", 1, "look at the thing", condition="true")
        self.assertEqual(self.sched.due(), [])  # interval not elapsed
        time.sleep(1.05)
        due = self.sched.due()
        self.assertEqual([j["id"] for j in due], [job_id])
        time.sleep(1.05)
        # Condition now fails: heartbeat stays quiet.
        self.sched.db.execute("UPDATE jobs SET condition='false' WHERE id=?",
                              (job_id,))
        self.sched.db.commit()
        self.assertEqual(self.sched.due(), [])

    def test_remove(self):
        job_id = self.sched.add_once("x", time.time() + 100, "p")
        self.assertTrue(self.sched.remove(job_id))
        self.assertFalse(self.sched.remove(job_id))


class SkillsTest(unittest.TestCase):
    def test_repo_skills_load(self):
        skills = load_skills(REPO_SKILLS)
        names = {s.name for s in skills}
        self.assertTrue({"shell", "files", "web-read", "git",
                         "self-test"} <= names)
        library = {"deep-research", "seo-audit", "long-form-writing",
                   "social-media-kit", "code-review", "translation",
                   "data-analysis", "email-drafting", "meeting-notes",
                   "website-health-check", "image-prompt-craft",
                   "site-signup-flow", "site-login-flow",
                   "blog-post-publish", "form-filling",
                   "account-profile-setup", "scheduled-site-task",
                   "captcha-handoff", "vps-administration",
                   "cpanel-administration"}
        self.assertTrue(library <= names, library - names)
        for s in skills:
            self.assertTrue(s.description)
            self.assertTrue(len(s.body) > 100)

    def test_parse_front_matter(self):
        skills = load_skills(REPO_SKILLS)
        shell = next(s for s in skills if s.name == "shell")
        self.assertIn("safety blocklist", shell.body)
        self.assertNotIn("---", shell.body)

    def test_prompt_section(self):
        skills = load_skills(REPO_SKILLS)
        text = prompt_section(skills)
        self.assertIn("## Skill: self-test", text)


if __name__ == "__main__":
    unittest.main()
