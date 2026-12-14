import tempfile
import unittest
from unittest import mock

import drilling_calc as d
import equations


def ask(q):
    p = d.reply_payload(q)
    return p["message"] if p else None


class DrillingCalcTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        patch = mock.patch.object(equations.settings, "EXTRACTED_DATA_DIR", folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)

    def test_hydrostatic(self):
        m = ask("What's the hydrostatic pressure at 10,000 ft with 12 ppg mud?")
        self.assertIn("6,240 psi", m)
        self.assertIn("0.052*MW*TVD", m)

    def test_hydrostatic_metres_converted(self):
        self.assertIn("5,118 psi", ask("hydrostatic pressure at 3000 m with 10 ppg mud"))

    def test_missing_input_is_asked_not_guessed(self):
        m = ask("calculate hydrostatic pressure with 12 ppg mud")
        self.assertIn("still need", m)
        self.assertIn("depth", m)

    def test_archie(self):
        m = ask("Archie Sw with Rw 0.05, Rt 20 and porosity 20%")
        self.assertIn("Water saturation (Archie): 0.25", m)
        self.assertIn("default set in Settings", m)

    def test_archie_custom_exponent(self):
        self.assertNotIn("0.25", ask("Archie Sw Rw 0.05 Rt 20 porosity 0.2 m=1.8"))

    def test_sonic_porosity(self):
        m = ask("porosity from sonic DT 90 us/ft sandstone")
        self.assertIn("0.2584", m)

    def test_sonic_asks_for_lithology(self):
        self.assertIn("matrix", ask("sonic porosity with DT 90"))

    def test_report_questions_not_hijacked(self):
        self.assertIsNone(ask("What does the report say about water saturation?"))
        self.assertIsNone(ask("What mud weight was used on page 12?"))




class BuiltinSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        patch = mock.patch.object(equations.settings, "EXTRACTED_DATA_DIR", folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)

    def test_three_builtins_are_listed_and_cannot_be_removed(self):
        names = [e["name"] for e in equations.list_equations()]
        self.assertEqual(len(names), 3)
        with self.assertRaises(ValueError):
            equations.delete_equation("builtin_hydrostatic")

    def test_editing_a_builtin_changes_the_answer(self):
        e = equations.list_equations()[0]
        equations.update_equation(e["id"], e["name"], "P = 0.1*MW*TVD", e["variables"], ", ".join(e["keywords"]), "psi", "")
        self.assertIn("1,200 psi", d.reply_payload("hydrostatic pressure at 1000 ft with 12 ppg")["message"])

    def test_turning_a_builtin_off_stops_it(self):
        equations.set_enabled("builtin_hydrostatic", False)
        self.assertIsNone(d.reply_payload("hydrostatic pressure at 1000 ft with 12 ppg"))


if __name__ == "__main__":
    unittest.main()
