import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant.brain import Brain
from envoyclaw.channels import telegram
from envoyclaw.config import save_config
from envoyclaw.daemon import Daemon
from envoyclaw.providers import ProviderChain


class FakeProvider:
    def __init__(self, replies):
        self.name = "fake"
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, max_tokens=2048):
        self.seen.append(messages)
        return self.replies.pop(0)


class FakeClient:
    def __init__(self):
        self.sent = []
        self.typed = []

    def send(self, chat_id, text, buttons=None):
        self.sent.append((chat_id, text))

    def typing(self, chat_id):
        self.typed.append(chat_id)


def update(text="hi", user_id=42, chat_type="private", is_bot=False,
           uid=7):
    return {"update_id": uid, "message": {
        "from": {"id": user_id, "is_bot": is_bot},
        "chat": {"id": user_id, "type": chat_type}, "text": text}}


class ParseTest(unittest.TestCase):
    def test_private_text(self):
        self.assertEqual(telegram.parse_update(update("hello")),
                         (42, 42, "hello", 7))

    def test_ignores_groups_bots_and_non_text(self):
        self.assertIsNone(telegram.parse_update(update(chat_type="group")))
        self.assertIsNone(telegram.parse_update(update(is_bot=True)))
        self.assertIsNone(telegram.parse_update({"update_id": 1}))
        u = update()
        del u["message"]["text"]
        self.assertIsNone(telegram.parse_update(u))

    def test_owner_check(self):
        cfg = {"owner_telegram_ids": [42]}
        self.assertTrue(telegram.is_owner(cfg, 42))
        self.assertTrue(telegram.is_owner(cfg, "42"))
        self.assertFalse(telegram.is_owner(cfg, 43))
        self.assertFalse(telegram.is_owner({}, 42))

    def test_split_text(self):
        parts = telegram.split_text("a\n" * 5000)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 4096 for p in parts))
        self.assertEqual(telegram.split_text(""), ["(empty reply)"])

    def test_token_missing(self):
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("TELEGRAM_BOT_TOKEN_FILE", None)
        with self.assertRaises(telegram.TelegramError):
            telegram.load_token()


class PollTest(unittest.TestCase):
    def test_poll_dispatches_and_advances_offset(self):
        class C:
            def __init__(self):
                self.calls = []

            def get_updates(self, offset):
                self.calls.append(offset)
                if len(self.calls) == 1:
                    return [update("one", uid=10), update("x", uid=11,
                                                          chat_type="group")]
                stop.set()
                return []

        import threading
        stop = threading.Event()
        got = []
        c = C()
        telegram.poll_forever(c, lambda u, ch, t: got.append(t),
                              stop=stop, sleep=lambda s: None)
        self.assertEqual(got, ["one"])
        self.assertEqual(c.calls, [None, 12])


class DaemonTelegramTest(unittest.TestCase):
    def make(self, mode="chat", replies=("pong",)):
        home = tempfile.mkdtemp()
        save_config(home, {"owner_telegram_ids": [42],
                           "default_mode": mode})
        fake = FakeProvider(replies)
        d = Daemon(home, chain=ProviderChain([fake]))
        d.tg = FakeClient()
        return d, fake

    def test_owner_gets_chat_reply(self):
        d, fake = self.make()
        d.on_telegram(42, 42, "ping")
        self.assertEqual(d.tg.sent, [(42, "pong")])
        self.assertEqual(d.tg.typed, [42])

    def test_stranger_gets_silence(self):
        d, fake = self.make()
        d.on_telegram(99, 99, "ping")
        self.assertEqual(d.tg.sent, [])
        self.assertEqual(fake.seen, [])

    def test_chat_keeps_recent_history(self):
        d, fake = self.make(replies=("a", "b"))
        d.on_telegram(42, 42, "first")
        d.on_telegram(42, 42, "second")
        roles = [m["role"] for m in fake.seen[1]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])

    def test_help_and_commands_still_work(self):
        d, fake = self.make()
        d.on_telegram(42, 42, "help")
        self.assertIn("research", d.tg.sent[0][1])
        d.on_telegram(42, 42, "remember pet: cat")
        self.assertEqual(d.tg.sent[1][1], "Noted.")
        self.assertEqual(fake.seen, [])

    def test_notify_owners_uses_telegram(self):
        d, fake = self.make()
        d.notify_owners("REMINDER: call rahim")
        self.assertEqual(d.tg.sent, [(42, "REMINDER: call rahim")])

    def test_default_mode_goal_unchanged(self):
        home = tempfile.mkdtemp()
        save_config(home, {"owner_telegram_ids": [42]})
        brain = Brain(home, chain=ProviderChain([FakeProvider([])]))
        self.assertEqual(brain._cfg["default_mode"], "goal")


if __name__ == "__main__":
    unittest.main()
