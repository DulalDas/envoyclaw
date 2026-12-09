"""Real HTTP round trip against a local mock of the Telegram Bot API:
long poll, typing keep-alive, reply with thumbs buttons, button press."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import evalsuite, learninglog, selfcheck
from envoyclaw.channels import telegram
from envoyclaw.config import save_config
from envoyclaw.daemon import Daemon
from envoyclaw.learning import LearningStore
from envoyclaw.providers import ProviderChain


class MockTelegram:
    def __init__(self):
        self.calls = []
        self.queue = []
        self.lock = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                method = self.path.rsplit("/", 1)[-1]
                with outer.lock:
                    outer.calls.append((method, body))
                    result = []
                    if method == "getUpdates":
                        result, outer.queue = outer.queue, []
                        if not result:
                            time.sleep(0.05)
                out = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d/bot%%s/%%s" % self.server.server_port
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def push(self, update):
        with self.lock:
            self.queue.append(update)

    def sent(self, method):
        with self.lock:
            return [b for m, b in self.calls if m == method]

    def stop(self):
        self.server.shutdown()


class SlowModel:
    name = "slow"

    def chat(self, messages, max_tokens=2048):
        time.sleep(0.5)
        return "the answer"


def wait_for(fn, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


class TelegramE2ETest(unittest.TestCase):
    def test_full_round_trip(self):
        tmp = tempfile.TemporaryDirectory()
        save_config(tmp.name, {"default_mode": "chat",
                               "owner_telegram_ids": [42]})
        mock = MockTelegram()
        d = Daemon(tmp.name, chain=ProviderChain([SlowModel()]))
        d.tg = telegram.TelegramClient(token="T", api=mock.url, timeout=5)
        orig = telegram.TypingKeepAlive.__init__

        def fast(self, client, chat_id, every=4.0):
            orig(self, client, chat_id, every=0.1)
        telegram.TypingKeepAlive.__init__ = fast
        stop = threading.Event()
        th = threading.Thread(target=telegram.poll_forever, args=(
            d.tg, d.on_telegram), kwargs={
                "stop": stop, "callback_handler": d.on_telegram_callback},
            daemon=True)
        try:
            # poll_forever uses get_updates long poll; shrink it for tests
            d.tg.get_updates = (lambda offset=None, poll_seconds=0,
                                _f=d.tg.get_updates: _f(offset, 0))
            th.start()
            mock.push({"update_id": 1, "message": {
                "chat": {"id": 42, "type": "private"},
                "from": {"id": 42}, "text": "tell me something"}})
            self.assertTrue(wait_for(lambda: mock.sent("sendMessage")))
            typing = mock.sent("sendChatAction")
            self.assertGreaterEqual(len(typing), 3)  # kept alive for ~0.5s
            msg = mock.sent("sendMessage")[0]
            self.assertEqual(msg["text"], "the answer")
            buttons = msg["reply_markup"]["inline_keyboard"][0]
            self.assertEqual([b["text"] for b in buttons],
                             ["\U0001f44d", "\U0001f44e"])
            n_typing = len(mock.sent("sendChatAction"))
            time.sleep(0.4)
            self.assertEqual(len(mock.sent("sendChatAction")), n_typing)
            mock.push({"update_id": 2, "callback_query": {
                "id": "cb1", "from": {"id": 42}, "data":
                buttons[0]["callback_data"],
                "message": {"chat": {"id": 42, "type": "private"}}}})
            self.assertTrue(wait_for(lambda: mock.sent("answerCallbackQuery")))
            self.assertTrue(wait_for(
                lambda: d.brain.learning.rating_stats()["up"] == 1))
            # a stranger gets silence
            before = len(mock.sent("sendMessage"))
            mock.push({"update_id": 3, "message": {
                "chat": {"id": 7, "type": "private"}, "from": {"id": 7},
                "text": "hello"}})
            time.sleep(1.0)
            self.assertEqual(len(mock.sent("sendMessage")), before)
        finally:
            stop.set()
            telegram.TypingKeepAlive.__init__ = orig
            time.sleep(0.2)
            mock.stop()
            tmp.cleanup()


class SelfCheckTest(unittest.TestCase):
    def test_smoke_ok_on_healthy_tree(self):
        tmp = tempfile.TemporaryDirectory()
        save_config(tmp.name, {})
        self.assertEqual(selfcheck.smoke(tmp.name), [])
        tmp.cleanup()

    def test_startup_guard_exits_on_broken_config(self):
        tmp = tempfile.TemporaryDirectory()
        with open(os.path.join(tmp.name, "config.json"), "w") as f:
            f.write("{not json")
        d = Daemon.__new__(Daemon)
        d.home = tmp.name
        with self.assertRaises(SystemExit):
            d.startup_guard()
        tmp.cleanup()

    def test_regression_warns_only_on_newly_broken_cases(self):
        tmp = tempfile.TemporaryDirectory()
        save_config(tmp.name, {})
        store = LearningStore(tmp.name)
        suite = evalsuite.Suite(store)
        suite.add("pnr seo", ["seo"])
        store.close()

        class R:
            name = "r"

            def __init__(self, tool):
                self.tool = tool

            def chat(self, m, max_tokens=2048):
                return json.dumps({"steps": [{"tool": self.tool,
                                              "arg": "x"}]})
        good = selfcheck.regression(tmp.name, ProviderChain([R("seo")]), {},
                                    force=True)
        self.assertEqual(good["broke"], [])
        bad = selfcheck.regression(tmp.name, ProviderChain([R("browse")]),
                                   {}, force=True)
        self.assertEqual(bad["broke"], ["pnr seo"])
        # a broken run must not overwrite the good baseline
        again = selfcheck.regression(tmp.name, ProviderChain([R("browse")]),
                                     {}, force=True)
        self.assertEqual(again["broke"], ["pnr seo"])
        tmp.cleanup()


class LearningLogTest(unittest.TestCase):
    def test_log_has_counts_and_no_private_text(self):
        tmp = tempfile.TemporaryDirectory()
        save_config(tmp.name, {})
        store = LearningStore(tmp.name)
        rid = store.log_run("o", "SECRET-REQUEST-TEXT", "SECRET-REPLY", [])
        store.rate(rid, 1)
        store.add_correction({"id": rid, "request": "SECRET-REQUEST-TEXT",
                              "reply": "x"}, "SECRET-WANTED")
        store.add_lesson("SECRET-LESSON text here")
        text = learninglog.build(tmp.name, store)
        self.assertIn("| Requests handled | 1 |", text)
        self.assertIn("100%", text)
        self.assertNotIn("SECRET", text)
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
