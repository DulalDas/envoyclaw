import os
import sys
import tempfile
import unittest
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import calc
from envoyclaw.assistant.brain import Brain

QUESTION = ("amar site er monthly traffic 12,000, conversion 3%, "
            "product price 499 taka. monthly revenue koto?")


class EvaluateTest(unittest.TestCase):
    def test_it_does_the_sum_exactly(self):
        self.assertEqual(calc.evaluate("12000*3/100*499"), Decimal("179640"))

    def test_percent_sign_works(self):
        self.assertEqual(calc.evaluate("12000*3%*499"), Decimal("179640"))

    def test_bengali_digits_and_thousands_commas(self):
        self.assertEqual(calc.evaluate("\u09e7\u09e8,000*3/100"),
                         Decimal("360"))

    def test_precedence_and_brackets(self):
        self.assertEqual(calc.evaluate("2+3*4"), Decimal("14"))
        self.assertEqual(calc.evaluate("(2+3)*4"), Decimal("20"))

    def test_it_refuses_anything_that_is_not_arithmetic(self):
        for bad in ("__import__('os')", "os.system('ls')", "2**999999999",
                    "1/0", "hello"):
            with self.assertRaises(calc.CalcError, msg=bad):
                calc.evaluate(bad)

    def test_formatting(self):
        self.assertEqual(calc.fmt(Decimal("179640")), "179,640")
        self.assertEqual(calc.fmt(Decimal("0.04")), "0.04")


class StepsTest(unittest.TestCase):
    def test_traffic_percent_price(self):
        steps = calc.steps_for(QUESTION)
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["value"], Decimal("360"))
        self.assertEqual(steps[-1]["value"], Decimal("179640"))
        self.assertIn("179,640", steps[-1]["line"])

    def test_a_percentage_on_its_own(self):
        steps = calc.steps_for("12,000 visitor er 3% koto")
        self.assertEqual(steps[-1]["value"], Decimal("360"))

    def test_a_total_from_several_rows(self):
        steps = calc.steps_for("ei maser khoroch: 1200, 800, 950, 300 - total koto")
        self.assertEqual(steps[-1]["value"], Decimal("3250"))

    def test_a_per_unit_price(self):
        steps = calc.steps_for("3 jon mile 1,200 taka, per person koto")
        self.assertEqual(steps[-1]["value"], Decimal("400"))

    def test_no_arithmetic_no_steps(self):
        self.assertEqual(calc.steps_for("calculatr.in er speed kemon"), [])

    def test_the_block_forbids_the_model_doing_its_own_sums(self):
        block = calc.block(QUESTION)
        self.assertIn("179,640", block)
        self.assertIn("\u09a8\u09bf\u099c\u09c7 \u09b9\u09bf\u09b8\u09be\u09ac", block)


class VerifyTest(unittest.TestCase):
    def test_a_wrong_number_gets_the_computed_one(self):
        fix = calc.verify("\u09ae\u09be\u09b8\u09bf\u0995 "
                          "\u09b0\u09c7\u09ad\u09bf\u09a8\u09bf\u0989 "
                          "\u09e7\u09ed, \u09ec\u09e6, \u09ea\u09e6\u09e6 "
                          "\u099f\u09be\u0995\u09be", QUESTION)
        self.assertIsNotNone(fix)
        self.assertIn("179,640", fix)

    def test_the_right_number_passes(self):
        self.assertIsNone(calc.verify("monthly revenue 179,640 taka", QUESTION))
        self.assertIsNone(calc.verify("\u09e7\u09ed\u09ef,\u09ec\u09ea\u09e6",
                                      QUESTION))

    def test_a_question_without_arithmetic_is_left_alone(self):
        self.assertIsNone(calc.verify("speed bhalo", "speed kemon"))


class CapabilityTest(unittest.TestCase):
    def test_calc_capability_answers_with_the_exact_value(self):
        self.assertEqual(calc.capability("12000*3/100*499"),
                         "12000*3/100*499 = 179,640")

    def test_calc_capability_usage(self):
        self.assertIn("calc 12000", calc.capability(""))


class BrainTest(unittest.TestCase):
    """The guarantee end to end: a model that gets the sum wrong still
    gives him the right number."""

    def _brain(self, reply):
        tmp = tempfile.mkdtemp()

        class Chain:
            def chat(self, messages, max_tokens=0, kind=None):
                return reply
        b = Brain(tmp, chain=Chain())
        b._route = lambda sender, text: None   # the plain chat path
        return b

    def test_a_wrong_model_sum_is_corrected(self):
        b = self._brain("\u09ae\u09be\u09b8\u09bf\u0995 "
                        "\u09b0\u09c7\u09ad\u09bf\u09a8\u09bf\u0989 "
                        "\u09e7\u09ed, \u09ec\u09e6, \u09ea\u09e6\u09e6 "
                        "\u099f\u09be\u0995\u09be\u0964")
        out = str(b.handle("o", QUESTION))
        self.assertIn("179,640", out)

    def test_a_right_model_sum_is_not_repeated(self):
        b = self._brain("monthly revenue 179,640 taka")
        out = str(b.handle("o", QUESTION))
        self.assertEqual(out.count("179,640"), 1)

    def test_a_question_without_arithmetic_is_untouched(self):
        b = self._brain("calculatr.in er speed bhalo")
        out = str(b.handle("o", "calculatr.in er speed kemon"))
        self.assertNotIn("179,640", out)

    def test_a_wrong_sum_in_a_tool_answer_is_corrected(self):
        from envoyclaw.assistant import router as router_mod
        tmp = tempfile.mkdtemp()

        class Chain:
            def chat(self, messages, max_tokens=0, kind=None):
                return ("\u09ae\u09be\u09b8\u09bf\u0995 "
                        "\u09b0\u09c7\u09ad\u09bf\u09a8\u09bf\u0989 "
                        "\u09e7\u09ed, \u09ec\u09e6, \u09ea\u09e6\u09e6 "
                        "\u099f\u09be\u0995\u09be\u0964")
        b = Brain(tmp, chain=Chain())
        steps = router_mod.Steps()
        steps.append(("calc", "12000*3/100*499"))
        orig = router_mod.plan
        router_mod.plan = lambda *a, **k: steps
        try:
            out = str(b.handle("o", QUESTION))
        finally:
            router_mod.plan = orig
        self.assertIn("179,640", out)


if __name__ == "__main__":
    unittest.main()
