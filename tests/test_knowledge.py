import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import editor, media, sitefacts


class SiteFactsTest(unittest.TestCase):
    def test_a_named_site_brings_its_own_rules(self):
        block = sitefacts.block("captions.site er homepage niye ki mone rakhte hobe?")
        self.assertIn("captions.site", block)
        self.assertIn("\u098f\u0995 \u09b8\u09cd\u0995\u09cd\u09b0\u09bf\u09a8", block)

    def test_pixeladjust_keeps_htaccess_and_security_txt(self):
        block = sitefacts.block("pixeladjust er zip download thik ache?")
        self.assertIn(".htaccess", block)
        self.assertIn("security.txt", block)

    def test_a_question_with_no_site_gets_no_block(self):
        self.assertEqual(sitefacts.block("kal bikel e brishti hobe?"), "")

    def test_his_own_file_can_override(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "site_facts.json"), "w") as f:
            json.dump({"calculatr.in": {"what": "test site",
                                        "must_not_break": ["nothing"]}}, f)
        self.assertIn("test site", sitefacts.block("calculatr.in", home))


class VisionRulesTest(unittest.TestCase):
    def test_the_vision_prompt_separates_seeing_from_guessing(self):
        rules = media.VISION_RULES.lower()
        self.assertIn("see", rules)
        self.assertIn("infer", rules)
        self.assertIn("deliberate design", rules)


class PreviewImageTest(unittest.TestCase):
    def test_a_preview_page_has_the_change_in_it(self):
        rec = {"id": "abc123", "site": "calculatr.in", "path": "about-us.php",
               "old": "a\nb\nc\n", "new": "a\nb\nNEW LINE\nc\n"}
        page = editor.make_diff(rec["old"], rec["new"], rec["path"])
        self.assertTrue(any("NEW LINE" in line for line in page))


if __name__ == "__main__":
    unittest.main()
