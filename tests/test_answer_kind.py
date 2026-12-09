"""The smart-tier split: analysis questions go to the smart provider,
short lookups stay on the fast chain."""

import unittest

from envoyclaw.assistant.brain import Brain
from envoyclaw.providers import SMART_KINDS


class AnswerKindTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain.__new__(Brain)  # no heavy init needed

    def test_open_ended_goes_smart(self):
        for text in ("amar calculatr.in site er jonno notun ki ki page banate pari?",
                     "loadbro.net er ranking kemon?",
                     "ei site er jonno SEO research koro",
                     "trending topic ber koro",
                     "ekta plan dao"):
            self.assertEqual(self.b._answer_kind(text), "analysis", text)

    def test_short_lookups_stay_fast(self):
        for text in ("hi", "kemon acho", "thanks", "amar site gulo thik ache?"):
            self.assertEqual(self.b._answer_kind(text), "answer", text)

    def test_analysis_is_a_smart_kind(self):
        self.assertIn("analysis", SMART_KINDS)


if __name__ == "__main__":
    unittest.main()
