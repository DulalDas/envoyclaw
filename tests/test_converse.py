import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import converse


class ConverseTest(unittest.TestCase):
    def test_needs_tools(self):
        for t in ("check https://a.io", "audit gotrek.world", "seo koro",
                  "dekho calculatr.in", "github repos"):
            self.assertTrue(converse.needs_tools(t), t)
        for t in ("hi", "tumi kemon acho", "what is a good morning habit",
                  "e.g. explain that again", "thanks bro"):
            self.assertFalse(converse.needs_tools(t), t)
        self.assertTrue(converse.needs_tools("how is calculatr doing",
                                             extra_words=["calculatr"]))

    def test_language(self):
        self.assertEqual(converse.language("ami kal ja korbo bolo"),
                         "banglish")
        self.assertEqual(converse.language("আজকের আবহাওয়া কেমন"), "bangla")
        self.assertEqual(converse.language("what is the weather"),
                         "english")
        self.assertIn("Bengali script", converse.language_hint("আমি"))
        # Bangla-always: the hint must never ask for English or Banglish
        for text in ("আমি", "ami kal ja korbo bolo", "what is the weather"):
            hint = converse.language_hint(text)
            self.assertNotIn("Reply in English", hint)
            self.assertNotIn("in English letters", hint)
        self.assertIn("ONE short question", converse.language_hint("hi"))
        self.assertIn("কাজ শুরু", converse.progress_note(["audit"],
                                                        "ami dekhbo"))
        # Bangla-always: even an English message gets the Bengali note.
        self.assertIn("কাজ শুরু", converse.progress_note(["audit"], "check"))

    def test_history_persists_and_caps(self):
        d = tempfile.mkdtemp()
        h = converse.HistoryStore(d, turns=2)
        for i in range(4):
            h.add("s", "q%d" % i, "a%d" % i)
        h2 = converse.HistoryStore(d, turns=2)
        got = h2.get("s")
        self.assertEqual(len(got), 4)
        self.assertEqual(got[-1], ("assistant", "a3"))
        self.assertEqual(oct(os.stat(h.path).st_mode & 0o777), "0o600")
        h.clear("s")
        self.assertEqual(converse.HistoryStore(d).get("s"), [])


if __name__ == "__main__":
    unittest.main()


from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.capabilities import Capability
from envoyclaw.config import save_config
from envoyclaw.providers import ProviderChain


class Prov:
    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, max_tokens=2048):
        self.seen.append(messages)
        return self.replies.pop(0) if self.replies else "ok"


def mk(replies, cfg=None):
    home = tempfile.mkdtemp()
    save_config(home, dict({"default_mode": "chat"}, **(cfg or {})))
    p = Prov(replies)
    return home, p, Brain(home, chain=ProviderChain([p]))


class BrainConverseTest(unittest.TestCase):
    def test_plain_chat_is_one_model_call(self):
        home, p, b = mk(["hello there"])
        self.assertEqual(b.handle("o", "tumi kemon acho bro"),
                         "hello there")
        self.assertEqual(len(p.seen), 1)  # no router call first
        system = p.seen[0][0]["content"]
        self.assertIn("Banglish", system)

    def test_tool_message_still_goes_through_router(self):
        home, p, b = mk(['{"steps":[]}', "chat answer"])
        b.handle("o", "what about gotrek.world please")
        self.assertGreaterEqual(len(p.seen), 2)  # router ran first

    def test_fast_chat_can_be_switched_off(self):
        home, p, b = mk(['{"steps":[]}', "x"], {"fast_chat": False})
        b.handle("o", "tumi kemon acho bro")
        self.assertEqual(len(p.seen), 2)

    def test_context_survives_restart_and_commands_are_recorded(self):
        home, p, b = mk(["first answer"])
        b.handle("o", "my favourite trek is abc")
        b.handle("o", "remember colour: blue")
        p2 = Prov(["second"])
        b2 = Brain(home, chain=ProviderChain([p2]))
        b2.handle("o", "which one did i say")
        roles = [m["content"] for m in p2.seen[-1]]
        self.assertIn("my favourite trek is abc", roles)
        self.assertIn("first answer", roles)

    def test_progress_note_before_slow_tool(self):
        home, p, b = mk(['{"steps":[{"tool":"audit","arg":"https://a.io"}]}',
                         "done"])
        b.registry.register(Capability("audit", "t", lambda a: "TITLE ok"))
        sent = []
        b.notifier = sent.append
        b.handle("o", "ami a.io audit korte chai")
        self.assertTrue(any("একটু অপেক্ষা" in str(s) for s in sent), sent)

    def test_secret_command_output_not_stored_in_history(self):
        home, p, b = mk(["x"])
        b.registry.register(Capability("vps", "t", lambda a: "SECRETDATA"))
        b.handle("o", "vps web disk")
        self.assertNotIn("SECRETDATA", str(b._hist.get("o")))
