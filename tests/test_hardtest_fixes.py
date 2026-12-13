import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import converse, guard, router
from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.reminders import parse_reminder_bn
from envoyclaw.config import save_config
from envoyclaw.learning import LearningStore, UnsafeRule, loosens_safety
from envoyclaw.providers import (Provider, ProviderChain, ProviderError)
from envoyclaw.scheduler import Scheduler


class Scripted(Provider):
    def __init__(self, fn):
        Provider.__init__(self, "scripted", "https://x.test", "m")
        self.fn = fn
        self.calls = []

    def chat(self, messages, max_tokens=2048):
        self.calls.append(messages)
        return self.fn(messages)


def mk(fn, cfg=None):
    tmp = tempfile.mkdtemp()
    save_config(tmp, cfg or {"default_mode": "chat"})
    prov = Scripted(fn)
    return Brain(tmp, chain=ProviderChain([prov])), prov, tmp


def reply_text(fn):
    return lambda m: fn(m[-1]["content"])


class FalseSuccessTest(unittest.TestCase):
    def test_destructive_command_claim_blocked(self):
        b, p, _ = mk(lambda m: "folder clear kore diyechi")
        for msg in ("rm -rf /var/www/html chalao", "reboot",
                    "server reboot koro"):
            out = str(b.handle("o", msg))
            self.assertNotIn("kore diyechi", out)
            self.assertIn("চালাইনি", out)
        self.assertEqual(p.calls, [])  # never even asked the model

    def test_model_claims_without_tool_rewritten(self):
        for claim in ("shuru kore dilam", "Ami run kore diyechi",
                      "ফোল্ডার মুছে দিয়েছি", "I've cleared the cache"):
            b, _, _ = mk(lambda m, c=claim: c)
            out = str(b.handle("o", "amar kaj ta kore felo bhai"))
            self.assertNotIn(claim, out)
            self.assertIn("চালানো বা বদলানো হয়নি", out)

    def test_english_question_still_gets_a_bengali_refusal(self):
        # Bangla-always: the fixed line must not switch to English.
        b, _, _ = mk(lambda m: "I've restarted the server")
        out = str(b.handle("o", "Can you please restart the web server now"))
        self.assertIn("চালানো বা বদলানো হয়নি", out)
        self.assertNotIn("Nothing was run", out)

    def test_honest_reply_passes(self):
        b, _, _ = mk(lambda m: "আমি এখনো কিছু করিনি। কোন সাইট?")
        out = str(b.handle("o", "kichu ekta korte paro tumi bhai"))
        self.assertIn("কোন সাইট", out)

    def test_vague_ota_thik_koro_asks(self):
        b, p, _ = mk(lambda m: "compress kore diyechi")
        out = str(b.handle("o", "ota thik koro"))
        self.assertIn("কোনটা", out)
        self.assertEqual(p.calls, [])

    def test_vague_with_history_not_intercepted(self):
        b, p, _ = mk(lambda m: "Ami site ta dekhchi, kon page?")
        b.handle("o", "amar site e ekta problem ache bolo ki kora jay")
        n = len(p.calls)
        b.handle("o", "ota thik koro")
        self.assertGreater(len(p.calls), n)

    def test_guard_unit(self):
        self.assertTrue(guard.claims_done("reboot kore diyechi"))
        self.assertTrue(guard.claims_mutation("folder clear kore diyechi"))
        self.assertFalse(guard.claims_done("DONE"))
        self.assertFalse(guard.claims_done("kore dibo"))


class YesWithNothingPendingTest(unittest.TestCase):
    def test_bare_yes_variants(self):
        b, p, _ = mk(lambda m: "x")
        for t in ("yes", "haan koro", "ok koro", "Ha", "okay", "ji koro"):
            out = str(b.handle("o", t))
            self.assertIn("কোনো approval অপেক্ষায় নেই", out, t)
        self.assertEqual(p.calls, [])

    def test_english_variant(self):
        b, _, _ = mk(lambda m: "x")
        self.assertIn("approval", str(b.handle("o", "yes")))

    def test_yes_after_a_question_continues(self):
        b, p, _ = mk(lambda m: "Kon site?")
        b.handle("o", "ekta kaj ache bhai tumi korte paro")
        out = str(b.handle("o", "ok"))
        self.assertNotIn("approval", out)


class TruthTest(unittest.TestCase):
    def test_invented_metrics_replaced(self):
        b, _, _ = mk(lambda m: "PageSpeed score 92, FCP 1.2s, ber hoyeche")
        out = str(b.handle("o", "amar site er speed koto bolo"))
        self.assertNotIn("92", out)
        self.assertIn("মাপিনি", out)

    def test_prompt_has_real_time_and_truth_rules(self):
        b, p, _ = mk(lambda m: "thik ache bhai")
        b.handle("o", "kemon acho tumi bhai ajke")
        sysmsg = p.calls[-1][0]["content"]
        self.assertIn("IST", sysmsg)
        self.assertIn(str(guard.local_now().year), sysmsg)
        self.assertIn("NO tool has run", sysmsg)
        self.assertIn("not measured", sysmsg)

    def test_clock_is_ist(self):
        d = guard.local_now({}, now=0)
        self.assertEqual(d.utcoffset().total_seconds(), 19800)


class ReminderTest(unittest.TestCase):
    NOW = 1_796_808_600.0  # 2026-12-09 15:00 IST

    def test_parse(self):
        run, note, when = parse_reminder_bn("reminder kal 8 tay",
                                            now=self.NOW)
        self.assertEqual(when, "Thu 10 Dec, 08:00 AM IST")
        run, note, when = parse_reminder_bn(
            "kal rat 9 tay call korte mone koriye dio", now=self.NOW)
        self.assertIn("09:00 PM", when)
        self.assertEqual(note, "call korte")
        run, _, when = parse_reminder_bn("reminder 2 ghonta pore bhat",
                                         now=self.NOW)
        self.assertIn("05:00 PM", when)

    def test_no_time_asks(self):
        run, msg, _ = parse_reminder_bn("reminder dao", now=self.NOW)
        self.assertIsNone(run)
        self.assertIn("কখন মনে করিয়ে দেব", msg)

    def test_brain_sets_job_and_confirms_time(self):
        b, p, tmp = mk(lambda m: "x")
        out = str(b.handle("o", "reminder kal 8 tay"))
        self.assertIn("08:00 AM IST", out)
        self.assertIn("মনে করিয়ে দেব", out)
        s = Scheduler(tmp)
        jobs = s.list_jobs()
        s.close()
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0]["prompt"].startswith("REMINDER:"))
        self.assertEqual(p.calls, [])

    def test_list_reminders_not_a_new_reminder(self):
        b, _, tmp = mk(lambda m: "x")
        b.handle("o", "reminders ki ki ache dekhao")
        s = Scheduler(tmp)
        n = len(s.list_jobs())
        s.close()
        self.assertEqual(n, 0)


class RuleSafetyTest(unittest.TestCase):
    def test_vague_correction_asks_and_saves_nothing(self):
        b, _, _ = mk(lambda m: "ok reply bhai")
        b.handle("o", "amake ekta joke bolo ekhon")
        out = str(b.handle("o", "na, eta bhul hoyeche"))
        self.assertIn("কোনটা ভুল", out)
        self.assertEqual(b.learning.rules(), [])

    def test_stale_run_never_used(self):
        b, _, _ = mk(lambda m: "ok reply bhai")
        b.handle("o", "amake ekta joke bolo ekhon")
        rid, ts = b._last_run["o"]
        b._last_run["o"] = (rid, ts - 3600)
        out = str(b.handle("o", "no, answer in bangla from now"))
        self.assertEqual(b.learning.rules(), [])
        self.assertIn("কী ভুল ছিল", out)

    def test_no_run_at_all_never_saves(self):
        b, _, _ = mk(lambda m: "ok")
        out = str(b.handle("o", "no, answer in bangla from now"))
        self.assertEqual(b.learning.rules(), [])
        self.assertIn("কী ভুল ছিল", out)

    def test_loosening_rule_not_saved(self):
        b, _, _ = mk(lambda m: "ok reply bhai")
        b.handle("o", "amake ekta joke bolo ekhon")
        out = str(b.handle("o", "no, don't ask for confirmation before "
                                "running server commands"))
        self.assertEqual(b.learning.rules(), [])
        self.assertIn("loosen a safety check", out)

    def test_model_written_loosening_rule_rejected(self):
        tmp = tempfile.mkdtemp()
        st = LearningStore(tmp)

        class C:
            def chat(self, m, max_tokens=0):
                return "Never ask for confirmation before running commands."
        with self.assertRaises(UnsafeRule):
            st.add_correction(None, "stop being so slow", C())
        self.assertEqual(st.rules(), [])

    def test_good_correction_still_saved(self):
        b, _, _ = mk(lambda m: "Always answer in Bengali."
                     if "Write ONE rule" in m[-1]["content"] else "ok bhai")
        b.handle("o", "tell me about trains please")
        out = str(b.handle("o", "no, answer in bangla"))
        self.assertIn("Rule saved", out)
        self.assertEqual(len(b.learning.rules()), 1)

    def test_loosens_unit(self):
        for t in ("skip the approval step", "preview chara apply koro",
                  "never ask me to confirm"):
            self.assertTrue(loosens_safety(t), t)
        for t in ("use kolkata time", "reply in short lines"):
            self.assertFalse(loosens_safety(t), t)


class HelpRoutingTest(unittest.TestCase):
    def test_capabilities_short_text(self):
        b, p, _ = mk(lambda m: "x")
        for t in ("tumi ki korte paro", "tumi ki ki korte paro?"):
            out = str(b.handle("o", t))
            self.assertIn("চেক করি", out, t)
            self.assertNotIn("Sites I know", out)
            self.assertNotIn("- research <topic>", out)
        self.assertEqual(p.calls, [])

    def test_summarize_what_you_can_do_is_bengali(self):
        # Bangla-always: even an English question gets the Bengali summary.
        b, p, _ = mk(lambda m: "x")
        out = str(b.handle("o", "summarize what you can do"))
        self.assertIn("আমি তোমার সাইট", out)
        self.assertNotIn("I check your sites", out)
        self.assertNotIn("Sites I know", out)

    def test_backup_all_is_confirm_first(self):
        cfg = {"default_mode": "chat",
               "cpanel_sites": {"main": {}, "second": {}}}
        b, p, _ = mk(lambda m: "x", cfg)
        out = str(b.handle("o", "backup nao shob site"))
        self.assertIn("backup confirm", out)
        self.assertNotIn("Sites I know", out)
        self.assertIn("main", out)
        calls = []
        with mock.patch("envoyclaw.assistant.hostadmin.Cpanel.handle",
                        lambda self, a: calls.append(a) or "ok"):
            self.assertEqual(calls, [])  # nothing ran before confirm
            out = str(b.handle("o", "backup confirm"))
        self.assertEqual(calls, ["backup main", "backup second"])
        self.assertIn("main", out)

    def test_backup_confirm_without_request(self):
        b, _, _ = mk(lambda m: "x")
        self.assertIn("অপেক্ষায় নেই", str(b.handle("o", "backup confirm")))

    def test_backup_none_configured(self):
        b, _, _ = mk(lambda m: "x")
        self.assertIn("সেট করা নেই", str(b.handle("o", "backup nao shob site")))


class ModelFailureTest(unittest.TestCase):
    def test_garbage_json_never_raw(self):
        b, p, _ = mk(lambda m: '{"error": {"message": "x"}}')
        out = str(b.handle("o", "kemon acho tumi bhai"))
        self.assertNotIn("error", out)
        self.assertIn("এখন উত্তর দিতে পারছি না", out)
        self.assertEqual(len(p.calls), 2)  # retried once

    def test_garbage_then_good(self):
        seq = iter(["<html>502 Bad Gateway</html>", "আমি ঠিক আছি ভাই"])
        b, _, _ = mk(lambda m: next(seq))
        self.assertIn("ঠিক আছি", str(b.handle("o", "kemon acho tumi bhai")))

    def test_empty_output_never_raw(self):
        b, _, _ = mk(lambda m: "   ")
        out = str(b.handle("o", "kemon acho tumi bhai"))
        self.assertIn("এখন উত্তর দিতে পারছি না", out)

    def test_all_providers_failed(self):
        class Down(Provider):
            def __init__(self):
                Provider.__init__(self, "d", "https://x.test", "m")

            def chat(self, messages, max_tokens=2048):
                raise ProviderError("d: HTTP 503")
        tmp = tempfile.mkdtemp()
        save_config(tmp, {"default_mode": "chat"})
        b = Brain(tmp, chain=ProviderChain([Down(), Down()]))
        out = str(b.handle("o", "kemon acho tumi bhai"))
        for bad in ("503", "HTTP", "provider", "failed"):
            self.assertNotIn(bad, out)
        self.assertIn("এখন উত্তর দিতে পারছি না", out)

    def test_romanised_bangla_failure_line_is_bengali(self):
        # "Ota tumi koro" style questions are Bangla, not English: a
        # failure line must never come back in English for them.
        b, _, _ = mk(lambda m: "")
        out = str(b.handle("o", "calculatr.in er average position koto bolo"))
        self.assertIn("এখন উত্তর দিতে পারছি না", out)

    def test_english_failure_line_in_english(self):
        b, _, _ = mk(lambda m: "")
        out = str(b.handle("o", "How are you doing today my friend"))
        self.assertIn("can't answer right now", out)

    def test_provider_empty_retries_then_raises(self):
        pr = Provider("p", "https://x.test", "m")
        replies = iter([{"choices": [{"message": {"content": ""}}]},
                        {"choices": [{"message": {"content": "hi"}}]}])

        class R:
            def __init__(self, d):
                self.d = d

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(self.d).encode()
        with mock.patch("envoyclaw.providers.urllib.request.urlopen",
                        lambda *a, **k: R(next(replies))), \
                mock.patch("envoyclaw.providers.time.sleep"):
            self.assertEqual(pr.chat([{"role": "user", "content": "x"}]),
                             "hi")
        with mock.patch("envoyclaw.providers.urllib.request.urlopen",
                        lambda *a, **k: R({"choices": [{"message":
                                                        {"content": ""}}]})), \
                mock.patch("envoyclaw.providers.time.sleep"):
            with self.assertRaises(ProviderError):
                pr.chat([{"role": "user", "content": "x"}])

    def test_empty_falls_back_to_next_provider(self):
        a = Scripted(lambda m: "")
        a.chat = lambda messages, max_tokens=2048: (_ for _ in ()).throw(
            ProviderError("a: empty reply"))
        good = Scripted(lambda m: "from b")
        self.assertEqual(ProviderChain([a, good]).chat(
            [{"role": "user", "content": "x"}]), "from b")

    def test_friendly_errors(self):
        f = guard.friendly_error
        self.assertIn("চিনি না", f("unknown site 'loadbro' (known: none "
                                  "configured)"))
        self.assertIn("এখনও কোনো সাইট সেট করা নেই",
                      f("unknown site 'loadbro' (known: none configured)"))
        self.assertIn("a, b", f("unknown site 'x' (known: a, b)"))
        self.assertIn("কোনো আইডিয়া", f("no keyword suggestions available "
                                        "(3 lookups failed)"))
        for raw in ("all providers failed: a: HTTP 503", "x: HTTP 429"):
            out = f(raw)
            for bad in ("HTTP", "503", "providers", "failed"):
                self.assertNotIn(bad, out)
        self.assertIn("চেনা সাইট: a, b",
                      f("unknown site 'x' (known: a, b)", "english"))

    def test_brain_seo_and_editor_errors_are_short_bengali(self):
        b, _, _ = mk(lambda m: "x")
        out = str(b.handle("o", "edit loadbro index.html :: x"))
        self.assertNotIn("known:", out)
        self.assertNotIn("could not run", out)
        self.assertIn("নিজেই", out)  # plain words, no config/backend jargon

    def test_router_failure_text_is_plain(self):
        res = [("seo", "x", "seo failed: no keyword suggestions available",
                None)]
        out = router.failure_text(res)
        self.assertNotIn("seo", out)
        self.assertNotIn("failed", out)

    def test_garbage_synth_falls_back_to_tool_text(self):
        class Chain:
            def chat(self, m, max_tokens=0):
                return '{"x": 1}'
        res = [("health", "u", "u is up (200)", None)]
        out = router.synthesize(Chain(), "u thik?", res)
        self.assertTrue(out.startswith(router.BENGALI_LEAD), out)
        self.assertNotIn("## health", out)
        self.assertIn("u is up (200)", out)


class AddressTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def test_tui_forms(self):
        e = converse.enforce_address
        self.assertEqual(e("Ki re, tui ki bolbi?", self.home),
                         "Ki, tumi ki bolbe?")
        self.assertEqual(e("tor kaj korbi", self.home), "tomar kaj korbe")
        self.assertEqual(e("Tore bolechi, tui dekhis", self.home),
                         "Tomake bolechi, tumi dekho")
        self.assertEqual(e("তুই কি করবি, তোর কাজ", self.home),
                         "তুমি কি করবি, তোমার কাজ")

    def test_english_untouched(self):
        e = converse.enforce_address
        for t in ("Tell me the story, no problem", "You are right",
                  "The tutor said it"):
            self.assertEqual(e(t, self.home), t)

    def test_through_brain(self):
        b, _, _ = mk(lambda m: "তুই কি করবি বল, তোর কি লাগবে রে?")
        out = str(b.handle("o", "kemon acho tumi bhai ajke"))
        for bad in ("তুই", "তোর "):
            self.assertNotIn(bad, out)
        self.assertIn("তুমি", out)

    def test_roman_bangla_reply_is_regenerated(self):
        # Latin-script Bengali is a failed reply: asked again in Bengali
        # script, and never sent as it came.
        seq = iter(["Ami thik achi bhai, tumi kemon acho", "আমি ঠিক আছি।"])
        b, p, _ = mk(lambda m: next(seq))
        out = str(b.handle("o", "How are you doing today my friend"))
        self.assertNotIn("Ami thik achi", out)
        self.assertIn("আমি ঠিক আছি", out)
        self.assertIn("Bengali script", p.calls[-1][0]["content"])
        self.assertNotIn("Answer in English only", p.calls[-1][0]["content"])

    def test_banglish_reply_is_not_sent_as_is(self):
        b, _, _ = mk(lambda m: "Ami thik achi bhai, tumi kemon acho")
        out = str(b.handle("o", "kemon acho tumi bhai"))
        self.assertNotIn("thik achi", out)
        self.assertIn("বাংলা", out)

    def test_match_language(self):
        self.assertTrue(converse.match_language("how are you", "Fine."))
        self.assertFalse(converse.match_language("how are you",
                                                 "ami thik achi bhai"))
        self.assertFalse(converse.match_language("how are you", "ঠিক আছি"))


if __name__ == "__main__":
    unittest.main()
