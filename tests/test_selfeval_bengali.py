import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw import selfeval


class BengaliNumberTest(unittest.TestCase):
    def test_bengali_digits_count_as_the_tool_numbers(self):
        self.assertEqual(selfeval.unsupported_numbers(
            "\u09b0\u09c7\u09b8\u09aa\u09a8\u09cd\u09b8 \u099f\u09be\u0987\u09ae \u09e6.\u09e6\u09ec \u09b8\u09c7\u0995\u09c7\u09a8\u09cd\u09a1, "
            "\u098f\u09b8\u098f\u09b8\u098f\u09b2 \u09ec\u09e6 \u09a6\u09bf\u09a8 \u09ac\u09be\u0995\u09bf",
            "response time: 0.06s\nssl: 60 days left"), [])

    def test_no_doubt_note_when_every_number_is_measured(self):
        class Bad:
            def chat(self, messages, max_tokens=0):
                return '{"supported": false, "issue": "not sure"}'
        note = selfeval.check(
            Bad(), "calculatr.in er speed kemon", "response time: 0.06s",
            "\u09b0\u09c7\u09b8\u09aa\u09a8\u09cd\u09b8 \u099f\u09be\u0987\u09ae \u09e6.\u09e6\u09ec \u09b8\u09c7\u0995\u09c7\u09a8\u09cd\u09a1")
        self.assertEqual(note, "")

    def test_a_number_from_nowhere_is_still_caught(self):
        self.assertEqual(selfeval.unsupported_numbers(
            "\u09b8\u09cd\u09aa\u09bf\u09a1 \u09ef\u09ef.\u09eb", "response time: 0.06s"),
            ["99.5"])

    def test_devanagari_digits_too(self):
        self.assertEqual(selfeval.unsupported_numbers(
            "\u096c\u0966 \u0926\u093f\u0928", "ssl: 60 days left"), [])


if __name__ == "__main__":
    unittest.main()
