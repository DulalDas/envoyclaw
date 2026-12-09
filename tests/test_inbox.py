import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.channels import inbox, telegram


def wait(cond, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class PlanTest(unittest.TestCase):
    def t(self, text, user=1, chat=1):
        return ("text", user, chat, text)

    def test_short_chat_merges_in_order(self):
        u = inbox.plan([self.t("hi"), self.t("amar site"), self.t("down?")])
        self.assertEqual(u, [("text", 1, 1, "hi\namar site\ndown?")])

    def test_commands_and_approvals_stand_alone_in_order(self):
        u = inbox.plan([self.t("hello"), self.t("apply ab12"),
                        self.t("thanks"), self.t("yes")])
        self.assertEqual([x[3] for x in u],
                         ["hello", "apply ab12", "thanks", "yes"])

    def test_long_message_not_merged(self):
        long = "x " * 150
        u = inbox.plan([self.t("hi"), self.t(long), self.t("ok then")])
        self.assertEqual([x[3] for x in u], ["hi", long, "ok then"])

    def test_different_chats_not_merged(self):
        u = inbox.plan([self.t("a", chat=1), self.t("b", chat=2)])
        self.assertEqual(len(u), 2)

    def test_media_keeps_position(self):
        m = ("media", 1, 1, "photo", "fid", "", "image/png", 10)
        u = inbox.plan([self.t("one"), m, self.t("two")])
        self.assertEqual([x[0] for x in u], ["text", "media", "text"])

    def test_merge_cap(self):
        u = inbox.plan([self.t("m%d" % i) for i in range(10)])
        self.assertEqual(len(u), 2)
        joined = "\n".join(x[3] for x in u).split("\n")
        self.assertEqual(joined, ["m%d" % i for i in range(10)])


class InboxTest(unittest.TestCase):
    def test_two_rapid_messages_both_answered(self):
        got = []
        ib = inbox.Inbox(lambda u, c, t: got.append(t))
        ib.submit_text(1, 1, "apply one")
        ib.submit_text(1, 1, "apply two")
        self.assertTrue(wait(lambda: len(got) == 2))
        self.assertEqual(got, ["apply one", "apply two"])
        ib.close()

    def test_message_during_model_call_is_not_lost_and_ordered(self):
        got = []
        started = threading.Event()
        release = threading.Event()

        def slow(u, c, t):
            if t == "apply first":
                started.set()
                release.wait(5)
            got.append(t)

        ib = inbox.Inbox(slow)
        ib.submit_text(1, 1, "apply first")
        self.assertTrue(started.wait(5))
        # poller keeps accepting while the worker is busy
        t0 = time.time()
        ib.submit_text(1, 1, "apply second")
        ib.submit_text(1, 1, "apply third")
        self.assertLess(time.time() - t0, 0.5)
        self.assertEqual(got, [])
        release.set()
        self.assertTrue(wait(lambda: len(got) == 3))
        self.assertEqual(got, ["apply first", "apply second", "apply third"])
        ib.close()

    def test_backlog_of_short_chat_answered_together_without_loss(self):
        got = []
        started = threading.Event()
        release = threading.Event()

        def slow(u, c, t):
            if t == "apply first":
                started.set()
                release.wait(5)
            got.append(t)

        ib = inbox.Inbox(slow)
        ib.submit_text(1, 1, "apply first")
        started.wait(5)
        ib.submit_text(1, 1, "hi")
        ib.submit_text(1, 1, "one more thing")
        release.set()
        self.assertTrue(wait(lambda: len(got) == 2))
        self.assertEqual(got[1], "hi\none more thing")
        ib.close()

    def test_handler_error_does_not_stop_worker(self):
        got = []

        def h(u, c, t):
            if t == "apply boom":
                raise RuntimeError("x")
            got.append(t)

        ib = inbox.Inbox(h)
        ib.submit_text(1, 1, "apply boom")
        ib.submit_text(1, 1, "apply ok")
        self.assertTrue(wait(lambda: got == ["apply ok"]))
        ib.close()

    def test_poller_does_not_block_on_slow_handler(self):
        release = threading.Event()
        got = []

        def slow(u, c, t):
            release.wait(5)
            got.append(t)

        ib = inbox.Inbox(slow)

        class C:
            n = 0

            def get_updates(self, offset=None, poll_seconds=25):
                C.n += 1
                if C.n == 1:
                    return [
                        {"update_id": 1, "message": {
                            "message_id": 1, "text": "apply a",
                            "from": {"id": 42, "is_bot": False},
                            "chat": {"id": 42, "type": "private"}}},
                        {"update_id": 2, "message": {
                            "message_id": 2, "text": "apply b",
                            "from": {"id": 42, "is_bot": False},
                            "chat": {"id": 42, "type": "private"}}}]
                if C.n == 2:
                    stop.set()
                return []

        stop = threading.Event()
        t0 = time.time()
        telegram.poll_forever(C(), ib.submit_text, stop=stop,
                              sleep=lambda s: None)
        self.assertLess(time.time() - t0, 1)   # handler still blocked
        release.set()
        self.assertTrue(wait(lambda: got == ["apply a", "apply b"]))
        ib.close()


if __name__ == "__main__":
    unittest.main()
