import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import router

RES = [("seo", "emi", "Keyword ideas for online calculator", None)]


class Chain:
    """A model that answers each call from a list, remembering prompts."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, messages, max_tokens=0):
        self.prompts.append(messages[0]["content"])
        return self.replies.pop(0)


class SynthesizeBengaliTest(unittest.TestCase):
    def test_latin_answer_is_asked_again_in_bengali(self):
        c = Chain(["Keyword ideas for online calculator",
                   "কীওয়ার্ড আইডিয়া: online calculator, emi calculator।"])
        out = router.synthesize(c, "ki ki page banabo", RES)
        self.assertEqual(len(c.prompts), 2)
        self.assertIn("বাংলা", c.prompts[1])
        self.assertIn("কীওয়ার্ড আইডিয়া", out)

    def test_still_latin_gets_a_bengali_lead(self):
        c = Chain(["Keyword ideas for online calculator",
                   "Still an English answer for him here"])
        out = router.synthesize(c, "ki ki page banabo", RES)
        self.assertTrue(out.startswith(router.BENGALI_LEAD), out)
        self.assertIn("Still an English answer", out)

    def test_bengali_answer_is_not_touched(self):
        c = Chain(["কীওয়ার্ড আইডিয়া: online calculator।"])
        self.assertEqual(router.synthesize(c, "ki ki page banabo", RES),
                         "কীওয়ার্ড আইডিয়া: online calculator।")
        self.assertEqual(len(c.prompts), 1)

    def test_model_failure_still_returns_tool_text(self):
        class Bad:
            def chat(self, messages, max_tokens=0):
                return "}{"
        out = router.synthesize(Bad(), "u?", RES)
        self.assertTrue(out.startswith(router.BENGALI_LEAD), out)
        self.assertIn("Keyword ideas for online calculator", out)
        self.assertNotIn("## seo", out)

    def test_tool_heading_never_reaches_him(self):
        c = Chain(["## gh repos\n\u09b0\u09bf\u09aa\u09cb:\n- DulalDas/envoyclaw"])
        out = router.synthesize(c, "github a ki ki repo ache", RES)
        self.assertNotIn("## gh", out)
        self.assertIn("DulalDas/envoyclaw", out)

    def test_strip_headings_keeps_normal_lines(self):
        self.assertEqual(router.strip_headings("## gh repos\n\u09b0\u09bf\u09aa\u09cb"),
                         "\u09b0\u09bf\u09aa\u09cb")
        self.assertEqual(router.strip_headings("## \u0995\u09be\u099c (done)\nx"),
                         "## \u0995\u09be\u099c (done)\nx")

    def test_router_sends_idea_requests_to_chat(self):
        self.assertIn("ideas, suggestions, a plan", router.ROUTER_PROMPT)
        self.assertIn('{"steps": []} (ideas, no tool)',
                      router.ROUTER_PROMPT)


if __name__ == "__main__":
    unittest.main()
