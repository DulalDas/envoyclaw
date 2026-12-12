import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant.brain import Brain


class MemoryHistoryTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.b = Brain(self.home)
        self.b.notifier = lambda x: None

    def test_memory_lists_what_it_holds(self):
        self.b.memory.remember("calculatr", "owner keeps calculatr.in calculators")
        out = str(self.b._memory_view(""))
        self.assertIn("calculatr", out)

    def test_memory_search_finds_a_topic(self):
        self.b.memory.remember("linode", "server is a Linode in Mumbai")
        out = str(self.b._memory_view("linode"))
        self.assertIn("Linode", out)

    def test_history_finds_a_past_conversation_with_its_date(self):
        self.b.learning.log_run("o", "calculatr er speed kemon", "valo ache")
        out = str(self.b._history("speed"))
        self.assertIn("speed kemon", out)
        self.assertRegex(out, r"\d\d \w{3} \d\d:\d\d")

    def test_history_says_so_when_nothing_matches(self):
        self.b.learning.log_run("o", "calculatr er speed", "valo")
        self.assertIn("\u09aa\u09be\u0987\u09a8\u09bf", str(self.b._history("zzzz")))

    def test_history_never_shows_a_secret(self):
        self.b.learning.log_run("o", "amar key sk-abcdefghijklmnop1234567890",
                                "rakhlam")
        out = str(self.b._history("key"))
        self.assertNotIn("sk-abcdefghijklmnop1234567890", out)

    def test_both_are_registered_capabilities(self):
        names = self.b.registry.names()
        self.assertIn("memory", names)
        self.assertIn("history", names)


if __name__ == "__main__":
    unittest.main()
