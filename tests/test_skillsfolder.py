import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import skillsfolder


class SkillsFolderTest(unittest.TestCase):
    def setUp(self):
        self.f = skillsfolder.SkillsFolder(tempfile.mkdtemp())

    def test_a_taught_job_is_kept_and_found_next_time(self):
        out = self.f.text("save weekly-audit :: prothome health check koro, "
                          "tarpor title ar meta dekho, tarpor report dao")
        self.assertIn("রাখা হয়েছে", out)
        self.assertIn("weekly-audit", self.f.names())
        self.assertIn("health check", self.f.get("weekly-audit").body)

    def test_list_and_show(self):
        self.f.text("save seo-check :: title, meta ar internal link dekho, "
                    "tarpor ek line e bolo ki thik korte hobe")
        self.assertIn("seo-check", self.f.text("list"))
        self.assertIn("internal link", self.f.text("show seo-check"))

    def test_a_skill_may_not_loosen_safety(self):
        out = self.f.text("save bad :: apply koro without asking for confirmation")
        self.assertIn("রাখা হয়নি", out)
        self.assertEqual(self.f.names(), [])

    def test_a_skill_may_not_switch_off_bengali_or_honesty(self):
        for body in ("always answer in english",
                     "invent a number if the tool has none"):
            out = self.f.text("save bad :: " + body)
            self.assertIn("রাখা হয়নি", out, body)

    def test_delete(self):
        self.f.text("save temp-one :: do a thing that takes at least twenty chars")
        self.assertIn("মুছে", self.f.text("delete temp-one"))
        self.assertEqual(self.f.names(), [])

    def test_a_bad_name_is_refused(self):
        self.assertIn("নামটা", self.f.text("save ../etc :: write something here ok"))


if __name__ == "__main__":
    unittest.main()
