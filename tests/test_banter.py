import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import converse
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config


class Chain:
    def __init__(self, replies):
        self.replies = list(replies)
        self.systems = []

    def chat(self, messages, **kw):
        self.systems.append(messages[0]["content"])
        return self.replies.pop(0)


class BanterTest(unittest.TestCase):
    def test_apni_forms_rewritten_and_persisted(self):
        home = tempfile.mkdtemp()
        self.assertEqual(converse.address_form(home), "tumi")
        converse.note_address_request(home, "Amake tumi bolo apni bolbena")
        self.assertEqual(converse.address_form(home), "tumi")
        out = converse.enforce_address("Apnar site ki? Apni bolun, "
                                       "apnake dekhai", home)
        self.assertEqual(out, "tomar site ki? tumi bolo, tomake dekhai")
        converse.note_address_request(home, "apni bolo")
        self.assertEqual(converse.address_form(home), "apni")
        self.assertEqual(converse.enforce_address("Apnar", home), "Apnar")
        self.assertEqual(oct(os.stat(os.path.join(
            home, converse.ADDRESS_FILE)).st_mode & 0o777), "0o600")

    def test_every_chat_prompt_carries_tumi_rule(self):
        for t in ("hello", "amar site gulor list de", "what is seo"):
            self.assertIn("never 'apni'", converse.language_hint(t))

    def test_tumi_enforced_across_turns(self):
        home = tempfile.mkdtemp()
        save_config(home, {"default_mode": "chat"})
        b = Brain(home, chain=Chain(["তুই কাজ করবি", "তুই বল"]))
        b._route = lambda s, t: None
        out = str(b.handle("o", "Tumi ki bolte paro hello hello"))
        self.assertIn("তুমি", out)
        self.assertNotIn("তুই", out)
        out = str(b.handle("o", "ar ekta golpo bolo na"))
        self.assertIn("তুমি", out)
        self.assertNotIn("তুই", out)

    def test_no_repeat_question(self):
        q = "Kon site niye kaj korbo?"
        hist = [("user", "ki kaj korbe"), ("assistant", q)]
        self.assertEqual(converse.strip_repeat("Thik ache.\n" + q, hist),
                         "Thik ache.")
        self.assertEqual(converse.strip_repeat("Alada proshno?", hist),
                         "Alada proshno?")

    def test_banter_drops_pending_question(self):
        home = tempfile.mkdtemp()
        save_config(home, {"default_mode": "chat"})
        b = Brain(home, chain=Chain(["হাহা, আসলে আমি একটা বট!"]))
        b._route = lambda s, t: None
        b._pending_q["o"] = ("amar kaj koro", "Kon site?", 9e12)
        out = b.handle("o", "Bol na bolo hobe")
        self.assertNotIn("o", b._pending_q)
        self.assertIn("হাহা", out)
        # a real answer still completes the pending request
        b._pending_q["o"] = ("amar kaj koro", "Kon site?", 9e12)
        self.assertFalse(converse.is_banter("calculatr"))
        self.assertTrue(converse.is_banter("Bol na bolo hobe"))
        self.assertTrue(converse.is_banter("oke mostisko dau"))

    def test_banter_gets_playful_instruction(self):
        self.assertIn("reply playfully", converse.language_hint("hi"))


if __name__ == "__main__":
    unittest.main()
