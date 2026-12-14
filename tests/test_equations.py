import tempfile
import unittest
from unittest import mock

import drilling_calc
import equations

BHP = [{"symbol": "MW", "label": "mud weight", "unit": "ppg"}, {"symbol": "TVD", "label": "depth", "unit": "ft"},
       {"symbol": "SIDPP", "label": "shut-in pressure", "unit": "psi", "default": 0}]


class EquationTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        patch = mock.patch.object(equations.settings, "EXTRACTED_DATA_DIR", self.dir.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.dir.cleanup)

    def add(self, **kw):
        args = dict(name="Bottomhole pressure", formula="BHP = 0.052*MW*TVD + SIDPP", variables=BHP,
                    keywords="bottomhole pressure, bhp", result_unit="psi")
        args.update(kw)
        return equations.add_equation(**args)

    def ask(self, q):
        payload = drilling_calc.reply_payload(q)
        return payload["message"] if payload else None

    def test_custom_equation_answers_with_working(self):
        self.add()
        m = self.ask("bottomhole pressure with 12 ppg mud at 10,000 ft")
        self.assertIn("6,240 psi", m)
        self.assertIn("0.052", m)
        self.assertIn("default set in Settings", m)
        self.assertIn("added by an admin", m)

    def test_number_with_another_variables_unit_is_not_stolen(self):
        # "annular pressure loss at 10,000 ft": the 10,000 belongs to the depth, not to the pressure loss
        self.add(name="ECD", formula="ECD = MW + APL/(0.052*TVD)", keywords="ecd", result_unit="ppg", variables=[
            {"symbol": "MW", "label": "mud weight", "unit": "ppg"},
            {"symbol": "APL", "label": "annular pressure loss", "unit": "psi"},
            {"symbol": "TVD", "label": "true vertical depth", "unit": "ft"}])
        m = self.ask("What's the ECD with 12 ppg mud, 250 psi annular pressure loss at 10,000 ft?")
        self.assertIn("12.48 ppg", m)

    def test_missing_value_is_asked(self):
        self.add()
        self.assertIn("depth", self.ask("calculate bottomhole pressure with 12 ppg"))

    def test_plain_report_question_not_hijacked(self):
        self.add()
        self.assertIsNone(self.ask("What was the bottomhole pressure on page 12?"))

    def test_disabled_equation_is_ignored(self):
        eq = self.add()
        equations.set_enabled(eq["id"], False)
        self.assertIsNone(self.ask("bhp with 12 ppg at 10000 ft"))

    def test_formula_cannot_run_code(self):
        for bad in ("__import__('os').system('x')", "MW.real", "open('f')", "MW if 1 else 2", "[MW]"):
            try:
                self.add(name="Bad " + bad[:5], formula="X = " + bad, variables=[{"symbol": "MW"}], keywords="bad")
            except ValueError:
                continue
            self.fail(f"accepted {bad}")

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.add(formula="BHP = 0.052*MW*TVD*Z")          # Z not declared
        with self.assertRaises(ValueError):
            self.add(keywords="")                              # no trigger word
        self.add()
        with self.assertRaises(ValueError):
            self.add()                                         # duplicate name

    def test_test_without_saving(self):
        r = equations.test_equation("Square", "X = A^2", [{"symbol": "A"}], "t", {"A": "3"})
        self.assertEqual(r["result"], 9.0)
        self.assertEqual(len(equations.list_equations()), 3)  # only the built-ins

    def test_division_by_zero_message(self):
        eq = self.add(name="Ratio", formula="R = A/B", variables=[{"symbol": "A"}, {"symbol": "B"}], keywords="ratio")
        self.assertIn("divides by zero", self.ask("ratio with A=1 and B=0"))


if __name__ == "__main__":
    unittest.main()
