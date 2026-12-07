"""The read-only MCP server over indexed reports (well_reports_mcp)."""

import unittest
from unittest import mock

from well_reports_mcp import server

DOCS = [
    {"source_name": "Talisman.pdf", "file_type": "pdf", "present_sections": ["BOP Equipment"] * 12,
     "missing_sections": [], "vector_indexed": 1},
    {"source_name": "Onshore (13).pdf", "file_type": "pdf", "present_sections": ["Wellhead"],
     "missing_sections": [], "vector_indexed": 1},
]


def indexed(docs=DOCS):
    return mock.patch.object(server, "_indexed_reports", return_value=docs)


class ResolveTests(unittest.TestCase):
    def test_exact_and_partial_names_resolve_case_insensitively(self):
        with indexed():
            self.assertEqual(server._resolve("talisman.pdf"), "Talisman.pdf")
            self.assertEqual(server._resolve("onshore"), "Onshore (13).pdf")

    def test_unknown_report_lists_the_available_ones(self):
        with indexed(), self.assertRaises(server.ReportError) as raised:
            server._resolve("../../etc/passwd")
        self.assertIn("Talisman.pdf", str(raised.exception))

    def test_ambiguous_name_is_refused(self):
        docs = [dict(DOCS[0], source_name="A-1.pdf"), dict(DOCS[0], source_name="A-2.pdf")]
        with indexed(docs), self.assertRaises(server.ReportError):
            server._resolve("a-")

    def test_blank_name_is_refused(self):
        with indexed(), self.assertRaises(server.ReportError):
            server._resolve("  ")


class ToolTests(unittest.TestCase):
    def test_list_reports_is_trimmed(self):
        with indexed():
            reports = server.list_reports()["reports"]
        self.assertEqual(reports[0]["tables_detected"], 12)
        self.assertLessEqual(len(reports[0]["example_tables"]), 8)

    def test_search_never_indexes_and_flags_weak_matches(self):
        found = {"matches": [{"text": "UNIHEAD BOP", "source_document": "Onshore (13).pdf",
                              "page_number": 2, "section": "Wellhead", "rerank_score": -6.5}]}
        with indexed(), mock.patch.object(server.knowledge_search, "search_knowledge", return_value=found) as search:
            result = server.search_report("onshore", "What is the BOP rating?")
        self.assertIs(search.call_args.kwargs["ingest"], False)
        self.assertEqual(result["match_strength"], "weak")
        self.assertIn("does not state", result["note"])
        self.assertEqual(result["passages"][0]["page"], 2)

    def test_strong_match_has_no_warning(self):
        found = {"matches": [{"text": "10,000 psi", "source_document": "Talisman.pdf", "page_number": 341,
                              "section": "BOP", "rerank_score": 3.2}]}
        with indexed(), mock.patch.object(server.knowledge_search, "search_knowledge", return_value=found):
            result = server.search_report("talisman", "BOP rating")
        self.assertEqual(result["match_strength"], "strong")
        self.assertNotIn("weak", result["note"])

    def test_long_passages_are_clipped(self):
        found = {"matches": [{"text": "x" * 5000, "source_document": "Talisman.pdf", "page_number": 1,
                              "section": "S", "rerank_score": 1.0}]}
        with indexed(), mock.patch.object(server.knowledge_search, "search_knowledge", return_value=found):
            result = server.search_report("talisman", "q")
        self.assertLess(len(result["passages"][0]["text"]), server.MAX_PASSAGE_CHARS + 10)

    def test_empty_query_is_refused(self):
        with indexed(), self.assertRaises(server.ReportError):
            server.search_report("talisman", " ")

    def test_table_rows_without_a_resolved_table_explain_themselves(self):
        record = {"section": "Casing Punch", "page_number": 4, "record_name": "Tubing", "data": {"md_top_ft": 1}}
        other = dict(record, section="Section Mill")
        result = {"matches": [record, other], "found": True, "count": 2, "resolved_section": None}
        with indexed(), mock.patch.object(server.well_data_search, "search_structured_data", return_value=result):
            out = server.get_table_rows("onshore", "how many casing entries")
        self.assertIn("Casing Punch", out["note"])
        self.assertIn("section=", out["note"])

    def test_findings_are_trimmed_to_useful_fields(self):
        raw = [{"message": "MD base shallower", "section": "S", "page_number": 2, "record_name": "r",
                "fingerprint": "secret-internal"}]
        with indexed(), mock.patch.object(server, "scan_document", return_value=raw):
            out = server.data_quality_findings("onshore")
        self.assertEqual(out["count"], 1)
        self.assertNotIn("fingerprint", out["findings"][0])

    def test_only_read_tools_are_exposed(self):
        import asyncio

        names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
        self.assertEqual(names, {"list_reports", "get_report_overview", "search_report",
                                 "get_table_rows", "data_quality_findings"})


if __name__ == "__main__":
    unittest.main()
