"""Tests for conservative generic parsing of report tables."""

import unittest

from rag.table_extractor import extract_table


class TableExtractorTests(unittest.TestCase):
    """Avoid interpreting a merged paragraph as a valid table header."""

    def test_merged_long_header_is_retained_as_unstructured_reviewable_data(self):
        merged_header = (
            "Time (From Duration Phase Sub Phase MD-To (m) Operation - To) (hr) "
            "00:00 and serviced TDS while preparing the equipment for the next operation. "
            "This is continuation text from the report rather than a column name."
        )
        result = extract_table([[merged_header], ["01:00 continued work"]], table_index=1)

        self.assertEqual(result["headers"], ["column_1"])
        self.assertEqual(result["rows"], [[merged_header], ["01:00 continued work"]])
        self.assertTrue(result["needs_review"])

    def test_normal_short_headers_still_parse(self):
        result = extract_table(
            [["Component", "MD Top (ft)", "Status"], ["Plug A", "6200", "Set"]],
            table_index=1,
        )

        self.assertEqual(result["headers"], ["Component", "MD Top (ft)", "Status"])
        self.assertEqual(result["rows"], [["Plug A", "6200", "Set"]])
        self.assertFalse(result["needs_review"])


if __name__ == "__main__":
    unittest.main()
