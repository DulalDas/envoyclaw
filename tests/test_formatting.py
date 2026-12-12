import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.channels import formatting


class FormattingTest(unittest.TestCase):
    def test_bold_becomes_real_bold(self):
        out = formatting.to_html("1. **\u099f\u09be\u0987\u099f\u09c7\u09b2** \u2014 "
                                 "\u099b\u09cb\u099f \u0995\u09b0\u09cb")
        self.assertIn("<b>", out)
        self.assertNotIn("**", out)

    def test_a_numbered_list_keeps_its_numbers_on_their_own_lines(self):
        out = formatting.to_html("1. one\n2. two\n3. three")
        self.assertEqual(out.splitlines(), ["1. one", "2. two", "3. three"])

    def test_dashes_become_bullets(self):
        out = formatting.to_html("- \u09aa\u09cd\u09b0\u09a5\u09ae\n- \u09a6\u09cd\u09ac\u09bf\u09a4\u09c0\u09df")
        self.assertTrue(out.startswith("\u2022 "), out)

    def test_html_in_his_own_words_is_escaped_not_rendered(self):
        out = formatting.to_html("a < b & c > d")
        self.assertIn("&lt;", out)
        self.assertIn("&amp;", out)

    def test_bengali_survives_untouched(self):
        text = "\u0986\u09ac\u09b9\u09be\u0993\u09df\u09be \u09a6\u09c7\u0996\u09be \u09af\u09be\u09df\u09a8\u09bf\u0964"
        self.assertEqual(formatting.to_html(text), text)

    def test_plain_fallback_has_no_markers(self):
        out = formatting.plain("**bold** \u098f\u09ac\u0982 *italic*")
        self.assertNotIn("**", out)
        self.assertNotIn("*", out)

    def test_structure_detection(self):
        self.assertTrue(formatting.has_structure("1. a\n2. b"))
        self.assertFalse(formatting.has_structure("ek line uttor"))


class SendTest(unittest.TestCase):
    def test_send_uses_html_and_falls_back_to_plain(self):
        from envoyclaw.channels import telegram
        calls = []

        class Fake(telegram.TelegramClient):
            def __init__(self):
                pass

            def call(self, method, params=None, timeout=None):
                calls.append(dict(params or {}))
                if (params or {}).get("parse_mode") == "HTML":
                    raise telegram.TelegramError("sendMessage: HTTP 400")
                return {}

        Fake().send("42", "1. **bold** step")
        self.assertEqual(calls[0].get("parse_mode"), "HTML")
        self.assertIn("<b>bold</b>", calls[0]["text"])
        self.assertNotIn("parse_mode", calls[1])
        self.assertIn("**", calls[1]["text"])


if __name__ == "__main__":
    unittest.main()
