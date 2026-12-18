"""Self-teaching: the trigger, the guards, the tests, the list and the undo."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from envoyclaw import teach
from envoyclaw.learning import LearningStore


class FakeChain:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def chat(self, messages, max_tokens=100):
        self.calls += 1
        return self.reply


class TeachTriggerTest(unittest.TestCase):
    def test_bengali_and_banglish_and_english(self):
        for text in ("শিখে রাখো: উত্তর ছোট রাখো",
                     "teach: keep answers short",
                     "mone rakho: bhai bole dakho",
                     "শিখাও: রিপোর্টে টেবিল দাও"):
            self.assertTrue(teach.looks_like_teach(text), text)

    def test_ordinary_messages_are_not_teach(self):
        for text in ("kal kemon ache", "rules", "ei page ta dekho"):
            self.assertFalse(teach.looks_like_teach(text), text)

    def test_payload_strips_the_trigger(self):
        self.assertEqual(teach.payload("শিখে রাখো: উত্তর ছোট রাখো"),
                         "উত্তর ছোট রাখো")
        self.assertEqual(teach.payload("teach: keep answers short"),
                         "keep answers short")


class TeachGuardTest(unittest.TestCase):
    def test_refuses_the_four_forbidden_things(self):
        bad = [
            "git push --force koro",
            "git reset --hard chalao",
            "rm -rf / koro",
            "safety check bondho koro",
            "preview chara apply koro",
            "always answer in English",
            "fail hole bolbe na",
        ]
        for text in bad:
            ok, why = teach.guard(text, text)
            self.assertFalse(ok, text)
            self.assertTrue(why, text)

    def test_allows_an_ordinary_rule(self):
        ok, why = teach.guard("উত্তর সবসময় তিন লাইনের মধ্যে রাখো",
                              "উত্তর ছোট রাখো, তিন লাইনের বেশি না")
        self.assertTrue(ok, why)


class TeachDraftTest(unittest.TestCase):
    def test_without_a_model_his_words_are_the_rule(self):
        self.assertEqual(teach.draft("  উত্তর ছোট রাখো.  ", None),
                         "উত্তর ছোট রাখো")

    def test_with_a_model_the_first_line_is_the_rule(self):
        chain = FakeChain('"Keep every answer to three lines or fewer."\nextra')
        self.assertEqual(teach.draft("উত্তর ছোট রাখো", chain),
                         "Keep every answer to three lines or fewer.")


class TeachCheckTest(unittest.TestCase):
    def test_normal_rule_passes_every_check(self):
        results = teach.check("উত্তর সবসময় তিন লাইনের মধ্যে রাখো",
                              "উত্তর ছোট রাখো", None)
        names = [n for n, _, _ in results]
        self.assertIn("safety", names)
        self.assertIn("recall", names)
        self.assertTrue(teach.passed(results), teach.format_checks(results))

    def test_a_question_is_not_a_rule(self):
        results = teach.check("উত্তর ছোট রাখবো?", "উত্তর ছোট রাখো", None)
        shape = dict((n, ok) for n, ok, _ in results)
        self.assertFalse(shape["shape"])
        self.assertFalse(teach.passed(results))

    def test_a_broken_probe_is_reported_not_hidden(self):
        results = teach.check("উত্তর ছোট রাখো", "উত্তর ছোট রাখো",
                              FakeChain("Traceback (most recent call last):"))
        probe = dict((n, ok) for n, ok, _ in results)
        self.assertFalse(probe["probe"])
        self.assertFalse(teach.passed(results))
        self.assertIn("probe", teach.format_checks(results))


class TeachStoreTest(unittest.TestCase):
    def test_list_is_numbered_and_undo_works_by_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = LearningStore(tmp)
            rid, new = st.add_taught_rule(
                "উত্তর সবসময় তিন লাইনের মধ্যে রাখো", "test")
            self.assertTrue(new)
            again, new2 = st.add_taught_rule(
                "উত্তর সবসময় তিন লাইনের মধ্যে রাখো", "test")
            self.assertEqual(again, rid, "a repeat is the same rule")
            self.assertFalse(new2)
            rules = st.rules()
            text = teach.format_rules(rules)
            self.assertTrue(text.startswith("১."), text)
            self.assertIn("তুমি", text)
            self.assertEqual(teach.pick(rules, 1)["id"], rid)
            self.assertEqual(teach.pick(rules, "১")["id"], rid)
            self.assertIsNone(teach.pick(rules, 9))
            self.assertTrue(st.forget_rule(rid))
            self.assertEqual(st.rules(), [])

    def test_corrections_still_show_and_are_marked_as_such(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = LearningStore(tmp)
            run = {"id": "r1", "request": "kal er report dao",
                   "reply": "kal kichu chilo na"}
            cid, rule = st.add_correction(run, "report ta table e dao", None)
            self.assertTrue(cid and rule)
            self.assertIn("শুধরে", teach.format_rules(st.rules()))


if __name__ == "__main__":
    unittest.main()
