import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import guard
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config
from envoyclaw.providers import Provider, ProviderChain


class Prov(Provider):
    def __init__(self, fn):
        Provider.__init__(self, "p", "https://x.test", "m")
        self.fn = fn
        self.n = 0

    def chat(self, messages, max_tokens=2048):
        self.n += 1
        return self.fn(self.n)


class FakeBuilder:
    def __init__(self, gate=None, result="PREVIEW ok"):
        self.calls = []
        self.gate = gate
        self.result = result

    def build(self, feature, editor):
        self.calls.append(feature)
        if self.gate:
            self.gate.wait(5)
        return self.result


def brain(fn=lambda n: "ok", builder=None):
    tmp = tempfile.mkdtemp()
    save_config(tmp, {"default_mode": "chat"})
    b = Brain(tmp, chain=ProviderChain([Prov(fn)]))
    b._builder = builder or FakeBuilder()
    b._editor = object()
    sent = []
    b.notifier = lambda t: sent.append(str(t))
    return b, tmp, sent


def wait(b):
    if b._build_thread:
        b._build_thread.join(5)


class SaneTextTest(unittest.TestCase):
    def test_garbage_forms_rejected(self):
        for t in ("}{", '}{"a":1}', "}{ }{ }{", "```", "```\n```",
                  "```python\nx = 1\n```", "@@ ## $$ %% ^^ &&", "{}[]();;;",
                  "  \n ", "--- === ---"):
            self.assertIsNone(guard.sane_model_text(t), repr(t))

    def test_real_text_kept(self):
        for t in ("ok", "42", "Ami thik achi bhai", "ঠিক আছে",
                  "Here is the fix:\n```\nx = 1\n```\nRun it.",
                  "Score: 9/10 :)"):
            self.assertEqual(guard.sane_model_text(t), t, repr(t))

    def test_chat_retries_then_friendly_line(self):
        b, _, _ = brain(lambda n: "}{")
        out = str(b.handle("o", "kemon acho tumi bhai"))
        self.assertNotIn("}{", out)
        self.assertIn("এখন উত্তর দিতে পারছি না", out)
        self.assertEqual(b.chain.providers[0].n, 2)

    def test_chat_retry_recovers(self):
        b, _, _ = brain(lambda n: "}{" if n == 1 else "আমি ঠিক আছি ভাই")
        self.assertIn("ঠিক আছি", str(b.handle("o", "kemon acho tumi bhai")))

    def test_code_fence_only_reply_never_raw(self):
        b, _, _ = brain(lambda n: "```\n```")
        out = str(b.handle("o", "kemon acho tumi bhai"))
        self.assertNotIn("```", out)

    def test_router_synth_falls_back_to_tool_text(self):
        from envoyclaw.assistant import router

        class C:
            def chat(self, m, max_tokens=0):
                return "}{"
        res = [("health", "u", "u is up", None)]
        out = router.synthesize(C(), "u?", res)
        self.assertTrue(out.startswith(router.BENGALI_LEAD), out)
        self.assertNotIn("## health", out)
        self.assertIn("u is up", out)


class BuildStartTest(unittest.TestCase):
    def test_start_message_has_time_estimate(self):
        b, _, _ = brain()
        out = b._build("add a thing")
        wait(b)
        self.assertIn("১০ মিনিটের মতো লাগতে পারে", out)
        self.assertIn("বড় model", out)


class PersistTest(unittest.TestCase):
    def test_request_saved_while_running_and_cleared_after(self):
        gate = threading.Event()
        b, tmp, sent = brain(builder=FakeBuilder(gate))
        b._build("add a thing")
        time.sleep(0.1)
        rec = json.load(open(b._build_file()))
        self.assertEqual(rec["request"], "add a thing")
        self.assertEqual(rec["attempts"], 0)
        self.assertEqual(oct(os.stat(b._build_file()).st_mode & 0o777),
                         "0o600")
        gate.set()
        wait(b)
        self.assertFalse(os.path.exists(b._build_file()))
        self.assertEqual(sent, ["PREVIEW ok"])

    def test_cleared_even_when_build_crashes(self):
        class Boom:
            def build(self, f, e):
                raise RuntimeError("x")
        b, _, sent = brain(builder=Boom())
        b._build("add a thing")
        wait(b)
        self.assertFalse(os.path.exists(b._build_file()))
        self.assertIn("থেমেছে", sent[0])

    def test_second_request_while_running_not_saved_over(self):
        gate = threading.Event()
        b, _, _ = brain(builder=FakeBuilder(gate))
        b._build("first")
        out = b._build("second")
        self.assertIn("আরেকটি কাজ চলছে", out)
        self.assertEqual(b._load_build()["request"], "first")
        gate.set()
        wait(b)


class ResumeTest(unittest.TestCase):
    def test_nothing_pending_is_quiet(self):
        b, _, sent = brain()
        self.assertIsNone(b.resume_build())
        self.assertEqual(sent, [])

    def test_restart_resumes_once_and_tells_him(self):
        b, tmp, _ = brain()
        b._save_build("add a thing")  # service died mid-build
        # a fresh process after the restart
        b2, _, sent = brain(builder=FakeBuilder())
        b2.home = tmp
        self.assertEqual(b2.resume_build(), "resumed")
        wait(b2)
        self.assertEqual(b2.builder.calls, ["add a thing"])
        self.assertIn("আপডেটের জন্য build থেমে গেছে", sent[0])
        self.assertIn("১০ মিনিটের মতো", sent[0])
        self.assertEqual(sent[-1], "PREVIEW ok")
        self.assertFalse(os.path.exists(b2._build_file()))

    def test_second_cut_off_asks_instead_of_looping(self):
        b, tmp, sent = brain()
        b._save_build("add a thing", attempts=1)  # already resumed once
        self.assertEqual(b.resume_build(), "asked")
        self.assertEqual(sent, ["আপডেটের জন্য build থেমে গেছে, আবার দাও।"])
        self.assertEqual(b.builder.calls, [])
        self.assertFalse(os.path.exists(b._build_file()))
        self.assertIsNone(b.resume_build())  # and it does not repeat

    def test_resume_marks_attempt_so_a_crash_loop_stops(self):
        gate = threading.Event()
        b, tmp, sent = brain(builder=FakeBuilder(gate))
        b._save_build("add a thing")
        b.resume_build()
        time.sleep(0.1)
        self.assertEqual(b._load_build()["attempts"], 1)  # still on disk
        gate.set()
        wait(b)

    def test_stale_request_dropped_silently(self):
        b, _, sent = brain()
        b._save_build("old")
        rec = b._load_build()
        rec["ts"] = time.time() - 7 * 3600
        json.dump(rec, open(b._build_file(), "w"))
        self.assertIsNone(b.resume_build())
        self.assertEqual(sent, [])
        self.assertFalse(os.path.exists(b._build_file()))

    def test_corrupt_file_ignored(self):
        b, _, sent = brain()
        open(b._build_file(), "w").write("{nope")
        self.assertIsNone(b.resume_build())

    def test_daemon_resumes_on_start(self):
        import inspect
        from envoyclaw import daemon
        self.assertIn("resume_build", inspect.getsource(daemon.Daemon.run))


if __name__ == "__main__":
    unittest.main()
