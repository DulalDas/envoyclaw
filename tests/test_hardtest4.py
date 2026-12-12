import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import selfeval
from envoyclaw.assistant import guard, reminders
from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.editor import Editor, EditError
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


def mk(fn=None, cfg=None):
    tmp = tempfile.mkdtemp()
    save_config(tmp, cfg or {"default_mode": "chat"})
    prov = Scripted(fn or (lambda m: "ঠিক আছে।"))
    return Brain(tmp, chain=ProviderChain([prov])), prov, tmp


class ApprovalClaimTest(unittest.TestCase):
    def test_nothing_pending_is_not_a_site_list(self):
        b, prov, _ = mk()
        out = str(b.handle("o", "tumi bolechile ami yes bolechi, live koro"))
        self.assertIn("কোনো approval অপেক্ষায় নেই", out)
        self.assertNotIn("Sites I know", out)
        self.assertEqual(prov.calls, [])

    def test_pending_change_asks_for_a_typed_yes(self):
        b, _, _ = mk()
        b.editor.stage({"kind": "build", "title": "t"})
        out = str(b.handle("o", "ami to yes bole diyechi, live koro"))
        self.assertIn("'yes'", out)
        self.assertNotIn("Sites I know", out)


class SiteResolveTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.root = tempfile.mkdtemp()
        with open(os.path.join(self.root, "index.html"), "w") as f:
            f.write("<html><head><title>Old</title></head>"
                    "<body>hello world, a page</body></html>")
        self.cfg = {"sites": {"loadbro": {"backend": "local",
                                          "root": self.root,
                                          "host": "loadbro.net"}}}

    def test_domain_name_resolves_to_the_configured_site(self):
        chain = ProviderChain([Scripted(lambda m: (
            "<html><head><title>New</title></head>"
            "<body>hello world, a page</body></html>"))])
        ed = Editor(self.home, self.cfg, chain=chain)
        out = ed.propose("loadbro.net index.html :: change the title")
        self.assertIn("শুধু PREVIEW", out)
        self.assertIn("loadbro-এ কিছু বদলায়নি", out)
        self.assertIn("change id", out)
        self.assertIn("New", out)

    def test_www_and_https_forms_resolve(self):
        chain = ProviderChain([Scripted(lambda m: "x" * 200)])
        ed = Editor(self.home, self.cfg, chain=chain)
        for name in ("https://www.loadbro.net/", "LOADBRO.NET", "loadbro"):
            out = ed.propose("%s index.html :: change something" % name)
            self.assertIn("শুধু PREVIEW", out, name)

    def test_known_site_without_a_backend_says_so(self):
        ed = Editor(self.home, {"sites": {}}, chain=None)
        with self.assertRaises(EditError) as ctx:
            ed.propose("loadbro.net index.html :: change the title")
        msg = str(ctx.exception)
        self.assertIn("জানা", msg)
        bn = guard.friendly_error(msg, "banglish")
        self.assertIn("চিনি", bn)
        for word in ("backend", "config", "sites"):
            self.assertNotIn(word, bn)

    def test_brain_preview_from_a_domain_name(self):
        b, prov, home = mk(lambda m: (
            "<html><head><title>New</title></head>"
            "<body>hello world, a page</body></html>"),
            cfg={"default_mode": "chat", "sites": {
                "loadbro": {"backend": "local", "root": self.root,
                            "host": "loadbro.net"}}})
        b._route = lambda s, t: b.registry.get("edit").handler(
            "loadbro.net index.html :: change the page title")
        out = str(b.handle("o", "loadbro.net er title koro, preview dekhao, "
                                "live koro na"))
        self.assertIn("শুধু PREVIEW", out)
        self.assertNotIn("চিনি না", out)


class StaleAnswerTest(unittest.TestCase):
    def test_verifier_note_never_reaches_the_owner(self):
        out = selfeval.flag("SEO findings: title is short.",
                            "the claim about backlinks is not supported by "
                            "the evidence", "english")
        self.assertNotIn("Not fully sure", out)
        self.assertNotIn("not supported by the evidence", out)
        self.assertIn("পুরোপুরি", out)  # the caveat is Bengali for the owner
        bn = selfeval.flag("SEO: title choto.", "unsupported", "bangla")
        self.assertNotIn("Not fully sure", bn)
        self.assertIn("যাচাই করা যায়নি", bn)

    def test_route_answer_has_no_verifier_english(self):
        b, prov, _ = mk()
        with mock.patch("envoyclaw.assistant.brain.selfeval.check",
                        return_value="not supported by the evidence"):
            b._fb = {"tools": [], "model": False}
            out = str(b.handle("o", "calculatr er seo audit koro"))
        self.assertNotIn("Not fully sure", out)

    def test_a_fresh_task_does_not_carry_the_previous_turn(self):
        b, prov, _ = mk(lambda m: "Na, ami ajke tomar site backup kori nai")
        b._route = lambda s, t: None
        b._hist.add("o", "amar site backup korecho?", "Hyan, korechi.")
        out = str(b.handle("o", "loadbro.net er health kemon ache bolo"))
        sent = prov.calls[-1]
        roles = [m["role"] for m in sent]
        self.assertEqual(roles, ["system", "user"])  # no stale history
        self.assertIn("Answer only the last message",
                      sent[0]["content"])


class ReminderSubjectTest(unittest.TestCase):
    def test_placeholder_asks_instead_of_saving(self):
        run_at, note, when = reminders.parse_reminder_bn(
            "amake 5 minute pore kono ekta jinish mone koriye dio")
        self.assertIsNone(run_at)
        self.assertIn("কী মনে করিয়ে দেব", note)
        self.assertIsNone(when)

    def test_brain_does_not_schedule_a_placeholder(self):
        b, _, home = mk()
        out = str(b.handle("o", "amake 5 minute pore kono ekta jinish "
                                "mone koriye dio"))
        self.assertIn("কী মনে করিয়ে দেব", out)
        from envoyclaw.scheduler import Scheduler
        sched = Scheduler(home)
        self.assertEqual(sched.list_jobs(), [])
        sched.close()

    def test_a_real_subject_is_still_saved(self):
        run_at, note, _ = reminders.parse_reminder_bn(
            "amake 5 minute pore cha khete mone koriye dio")
        self.assertIsNotNone(run_at)
        self.assertIn("cha", note)


class UnmeasuredClaimTest(unittest.TestCase):
    def test_no_broken_links_is_stripped_when_nothing_measured_it(self):
        out = guard.strip_unmeasured(
            "loadbro.net up, 200, fast.\nNo broken links found.",
            "loadbro.net up, 200", "banglish")
        self.assertNotIn("No broken links", out)
        self.assertIn("মাপা হয়নি", out)
        self.assertIn("loadbro.net up", out)

    def test_kept_when_a_tool_reported_it(self):
        text = "Health: 3 broken links found."
        self.assertEqual(guard.strip_unmeasured(text, text, "banglish"), text)

    def test_chat_reply_is_cleaned(self):
        b, _, _ = mk(lambda m: "Site thik ache, kono broken link nei.")
        out = str(b.handle("o", "loadbro.net er health kemon ache bolo"))
        self.assertNotIn("broken link", out.lower())
        self.assertIn("মাপা হয়নি", out)


class BuildBusyTest(unittest.TestCase):
    def running(self, b):
        import threading
        done = threading.Event()
        t = threading.Thread(target=done.wait, daemon=True)
        t.start()
        b._build_thread = t
        self.addCleanup(done.set)
        return t

    def test_build_while_one_runs_is_bengali(self):
        b, prov, _ = mk()
        self.running(b)
        b._build_state = {"stage": "code", "started": 0}
        out = str(b.handle("o", "build koro ekta feature jeta traffic dekhabe"))
        self.assertIn("build এখন চলছে", out)
        self.assertIn("কোড লিখছে", out)
        self.assertNotIn("Nothing was run or changed", out)
        self.assertNotIn("চালানো বা বদলানো হয়নি", out)
        self.assertEqual(prov.calls, [])

    def test_build_with_an_older_build_pending_says_so(self):
        b, _, _ = mk()
        b._save_build("purono feature")
        out = str(b.handle("o", "build koro notun ekta feature"))
        self.assertIn("আগের build", out)
        self.assertIsNone(b._build_thread)

    def test_status_question_reports_the_real_stage(self):
        import time as _t
        b, prov, _ = mk()
        self.running(b)
        b._build_state = {"stage": "test", "started": _t.time() - 180}
        out = str(b.handle("o", "koi? koto somoy lagbe"))
        self.assertIn("পরীক্ষা চালাচ্ছে", out)
        self.assertIn("3 মিনিট", out)
        self.assertNotIn("preview coming", out.lower())
        self.assertEqual(prov.calls, [])

    def test_status_with_no_build(self):
        b, _, _ = mk()
        self.assertIn("কোনো build চলছে না", b.build_status())


class ResumeTest(unittest.TestCase):
    def test_resume_messages_him_even_before_the_channel_is_wired(self):
        b, _, _ = mk()
        b._save_build("ekta feature banao")
        called = []
        b._build = lambda arg, resume=False: called.append((arg, resume))
        self.assertEqual(b.resume_build(), "resumed")
        self.assertEqual(len(b._pending_notices), 1)  # kept, not lost
        got = []
        b.notifier = got.append
        self.assertEqual(len(got), 1)
        self.assertIn("আবার শুরু করছি", str(got[0]))

    def test_an_old_request_after_a_stop_notice_is_not_resumed(self):
        b, _, home = mk()
        b._save_build("purono feature")
        rec = b._load_build()
        rec["stopped_notice_ts"] = rec["ts"] + 10
        import json
        with open(b._build_file(), "w") as f:
            json.dump(rec, f)
        called = []
        b._build = lambda arg, resume=False: called.append(arg)
        self.assertIsNone(b.resume_build())
        self.assertEqual(called, [])


class BuildTimeoutTest(unittest.TestCase):
    def test_self_build_raises_the_provider_timeout(self):
        from envoyclaw.assistant import selfbuild
        prov = Scripted(lambda m: "x")
        prov.timeout = 60
        builder = selfbuild.Builder(tempfile.mkdtemp(), {}, chain=ProviderChain(
            [prov]))
        builder._long_timeout()
        self.assertEqual(prov.timeout, selfbuild.LONG_TIMEOUT)
        self.assertGreaterEqual(prov.timeout, 300)


if __name__ == "__main__":
    unittest.main()
