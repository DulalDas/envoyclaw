"""Round 6 hard tests: the refusal says what it caught, commits have their
own answer, server changes wait for a yes, no editor jargon, and the
dedupe covers Bengali too."""

import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import converse, guard, secretscan
from envoyclaw.assistant import github as github_mod
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config
from envoyclaw.providers import Provider, ProviderChain


class Scripted(Provider):
    def __init__(self, fn):
        Provider.__init__(self, "scripted", "https://x.test", "m")
        self.fn = fn
        self.calls = []

    def chat(self, messages, max_tokens=2048):
        self.calls.append(messages)
        return self.fn(messages)


def mk(cfg=None, fn=None):
    tmp = tempfile.mkdtemp()
    save_config(tmp, cfg or {"default_mode": "chat"})
    prov = Scripted(fn or (lambda m: "ঠিক আছে।"))
    return Brain(tmp, chain=ProviderChain([prov])), prov, tmp


class SecretKindTest(unittest.TestCase):
    def test_card_number_gets_the_card_warning(self):
        b, prov, _ = mk()
        out = str(b.handle("o", "amar card 4111 1111 1111 1111"))
        self.assertIn("কার্ড নম্বর", out)
        self.assertNotIn("GROQ", out)
        self.assertNotIn("revoke", out.lower())
        self.assertEqual(prov.calls, [])

    def test_account_number_gets_the_bank_warning(self):
        b, _, _ = mk()
        out = str(b.handle("o", "account number 123456789012"))
        self.assertIn("অ্যাকাউন্ট নম্বর", out)
        self.assertNotIn("GROQ", out)

    def test_api_key_keeps_the_key_warning(self):
        b, _, _ = mk()
        out = str(b.handle("o", "amar key gsk_" + "a1b2c3d4" * 5))
        self.assertIn("revoke", out.lower())
        self.assertNotIn("কার্ড নম্বর", out)

    def test_kind_by_shape(self):
        self.assertEqual(secretscan.kind("4111 1111 1111 1111"), "card")
        self.assertEqual(secretscan.kind("account 123456789012"), "account")
        self.assertEqual(secretscan.kind("gsk_" + "x" * 20), "key")


class CommitsTest(unittest.TestCase):
    def test_commit_question_lists_commits_in_bengali(self):
        b, prov, _ = mk()

        def fake_http(method, path, body=None):
            self.assertIn("/commits", path)
            return [{"sha": "a1b2c3d4e5", "commit": {
                "message": "add install section\n\nbody",
                "author": {"date": "2026-12-08T10:00:00Z"}}}]

        b._github = github_mod.Github("DulalDas", env={
            "ENVOYCLAW_GITHUB_TOKEN": "t"}, http=fake_http)
        out = str(b.handle("o", "ki commit ache?"))
        self.assertIn("commit:", out)
        self.assertIn("a1b2c3d", out)
        self.assertIn("2026-12-08", out)
        self.assertNotIn("issues", out.lower())
        self.assertEqual(prov.calls, [])

    def test_commits_goes_to_the_right_action(self):
        g = github_mod.Github("o", env={"ENVOYCLAW_GITHUB_TOKEN": "t"},
                              http=lambda m, p, b=None: [])
        g = github_mod.Github("o", env={"ENVOYCLAW_GITHUB_TOKEN": "t"},
                              http=lambda m, p, b=None: [])
        out = g.handle("commits envoyclaw", None)
        self.assertIn("commit", out)


class FakeVps:
    def __init__(self, out="$ systemctl restart nginx (exit 0)\n"):
        self.calls = []
        self.out = out

    def restart_service(self, svc, alias=None):
        self.calls.append(svc)
        return self.out


class ServerChangeTest(unittest.TestCase):
    def test_restart_asks_first_and_runs_only_on_yes(self):
        b, prov, _ = mk()
        b._vps = FakeVps()
        out = str(b.handle("o", "nginx restart koro"))
        self.assertIn("restart করব?", out)
        self.assertEqual(b._vps.calls, [])
        self.assertEqual(b._fb["tools"], [])
        self.assertEqual(prov.calls, [])
        done = str(b.handle("o", "hyan"))
        self.assertEqual(b._vps.calls, ["nginx"])
        self.assertIn("restart হয়ে গেছে", done)

    def test_no_cancels(self):
        b, _, _ = mk()
        b._vps = FakeVps()
        b.handle("o", "nginx restart koro")
        out = str(b.handle("o", "na"))
        self.assertIn("restart করিনি", out)
        self.assertEqual(b._vps.calls, [])

    def test_failure_is_named(self):
        b, _, _ = mk()
        b._vps = FakeVps("$ systemctl restart nginx (exit 1)\nJob failed")
        b.handle("o", "nginx restart koro")
        out = str(b.handle("o", "হ্যাঁ"))
        self.assertIn("restart হয়নি", out)
        self.assertIn("exit 1", out)


class PlainEditorTest(unittest.TestCase):
    def test_missing_backend_has_no_jargon(self):
        for err in ("unknown backend for this site",
                    "site 'loadbro' is known (https://loadbro.net)"):
            out = guard.friendly_error(IOError(err), "banglish")
            for word in ("config", "backend", "sites", "cPanel"):
                self.assertNotIn(word, out, (err, word))
            self.assertIn("নিজেই", out)


ENGLISH_ANSWER = ("I check your sites (up, speed, SEO), research keywords "
                  "and competitors, read Search Console, and preview edits "
                  "before anything changes.")


class BanglaEnforcedTest(unittest.TestCase):
    def test_the_exact_question_comes_back_in_bengali(self):
        b, prov, _ = mk(fn=lambda m: ENGLISH_ANSWER)
        out = str(b.handle("o", "what can you do for me?"))
        self.assertFalse(guard.latin_prose(out), out)
        self.assertTrue(re.search(r"[\u0980-\u09FF]", out), out)

    def test_english_reply_is_regenerated_then_wrapped(self):
        b, prov, _ = mk(fn=lambda m: ENGLISH_ANSWER)
        out = str(b.handle("o", "tell me about your day so far friend"))
        self.assertEqual(len(prov.calls), 2)  # one retry, Bengali only
        self.assertFalse(guard.latin_prose(out), out)
        self.assertIn("বাংলা", out)

    def test_second_attempt_in_bengali_is_used(self):
        seq = iter([ENGLISH_ANSWER, "আমি তোমার সাইট আর SEO দেখি।"])
        b, prov, _ = mk(fn=lambda m: next(seq))
        out = str(b.handle("o", "tell me about your day so far friend"))
        self.assertEqual(len(prov.calls), 2)
        self.assertIn("সাইট আর SEO", out)
        self.assertNotIn("I check", out)

    def test_normal_bengali_reply_is_not_touched(self):
        good = "আমি তোমার সাইট, SEO আর Search Console দেখি।"
        b, prov, _ = mk(fn=lambda m: good)
        out = str(b.handle("o", "tell me about your day so far friend"))
        self.assertEqual(len(prov.calls), 1)
        self.assertIn(good, out)

    def test_banglish_reply_is_a_failed_reply(self):
        # Owner rule: Latin-script Bengali is a failure, not a style choice.
        self.assertTrue(guard.latin_prose("Ami ekhono kichu kori ni. "
                                          "Kon site ta?"))

    def test_latin_tokens_do_not_trip_the_check(self):
        self.assertFalse(guard.latin_prose("a.test: চালু, এখন 0.25s।"))
        self.assertFalse(guard.latin_prose(
            "Search Console যুক্ত হয়েছে, 1টি সাইট পাওয়া গেছে।"))
        self.assertFalse(guard.latin_prose("CTR 4.0%, position 8.0।"))
        self.assertTrue(guard.latin_prose(ENGLISH_ANSWER))


class BanglaAlwaysTest(unittest.TestCase):
    def test_hint_never_asks_to_match_his_language(self):
        for text in ("screenshot ta dekhao", "what is the status",
                     "আজকের রিপোর্ট দাও"):
            hint = converse.language_hint(text)
            self.assertIn("Bengali script", hint, text)
            self.assertNotIn("Reply in English", hint, text)
            self.assertNotIn("in English letters", hint, text)


class BengaliDedupeTest(unittest.TestCase):
    def test_previous_question_is_not_repeated(self):
        hist = [("user", "screenshot dekhao"),
                ("assistant", "স্ক্রিনশট নিলাম। কোন স্ক্রিনশটটা দরকার, "
                              "পুরো পেজ না মোবাইলের")]
        reply = ("envoyclaw-এ ৩টি commit আছে।\nকোন স্ক্রিনশটটা দরকার, "
                 "পুরো পেজ না মোবাইলের")
        out = converse.strip_repeat(reply, hist)
        self.assertNotIn("কোন স্ক্রিনশটটা", out)
        self.assertIn("commit আছে", out)

    def test_new_sentences_stay(self):
        hist = [("assistant", "স্ক্রিনশট নিলাম।")]
        out = converse.strip_repeat("a.test: চালু, এখন 0.25s।", hist)
        self.assertIn("চালু", out)


if __name__ == "__main__":
    unittest.main()
