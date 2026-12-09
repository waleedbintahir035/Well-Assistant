import tempfile
import unittest
from unittest import mock

from alerts import custom_rules, rules


def row(section="Perforation", **data):
    return {"section": section, "page_number": 3, "record_name": "x", "data": data}


class CustomRuleTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        patch = mock.patch.object(custom_rules.settings, "EXTRACTED_DATA_DIR", self.dir.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.dir.cleanup)

    def test_rule_flags_matching_rows_only(self):
        custom_rules.add_rule("Perforation", "md_top_ft", ">", "15000", "warning")
        found = rules.check_records([row(md_top_ft=16000), row(md_top_ft=9000)], "r.pdf")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "warning")
        self.assertTrue(found[0]["rule"].startswith("custom:"))

    def test_other_section_missing_and_text_cells_are_ignored(self):
        custom_rules.add_rule("Perforation", "md_top_ft", ">", "15000")
        rows = [row("Solid Plug", md_top_ft=16000), row(md_top_ft="-"), row(shot_type="x")]
        self.assertEqual(rules.check_records(rows, "r.pdf"), [])

    def test_text_contains_and_off_switch(self):
        rule = custom_rules.add_rule("Perforation", "shot_type", "contains", "jet")
        self.assertEqual(len(rules.check_records([row(shot_type="Jet shot")], "r.pdf")), 1)
        custom_rules.set_enabled(rule["id"], False)
        self.assertEqual(rules.check_records([row(shot_type="Jet shot")], "r.pdf"), [])
        self.assertTrue(custom_rules.delete_rule(rule["id"]))
        self.assertEqual(custom_rules.list_rules(), [])

    def test_bad_input_is_refused(self):
        for args in [("", "f", ">", "1"), ("S", "f", "??", "1"), ("S", "f", ">", "abc"), ("S", "f", ">", "")]:
            with self.assertRaises(ValueError):
                custom_rules.add_rule(*args)

    def test_built_in_checks_still_run_and_are_errors(self):
        found = rules.check_records([row(md_top_ft=5800, md_base_ft=3200)], "r.pdf")
        self.assertEqual(found[0]["severity"], "error")
