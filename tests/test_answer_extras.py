import unittest

from agent.extras import assess_confidence, build_table


def knowledge_result(score):
    return [{
        "tool": "search_knowledge", "status": "completed",
        "results": [{"matches": [{"text": "x", "rerank_score": score}]}],
    }]


class ConfidenceTests(unittest.TestCase):
    def test_exact_table_answers_are_high(self):
        self.assertEqual(assess_confidence("structured", {"passed": True}, [])["level"], "high")

    def test_passage_answers_follow_the_best_rerank_score(self):
        ok = {"passed": True}
        self.assertEqual(assess_confidence("llm", ok, knowledge_result(8.0))["level"], "high")
        self.assertEqual(assess_confidence("llm", ok, knowledge_result(2.0))["level"], "medium")
        self.assertEqual(assess_confidence("llm", ok, knowledge_result(-4.0))["level"], "low")

    def test_no_evidence_and_plain_chat_are_low(self):
        self.assertEqual(assess_confidence("no_evidence", {"passed": True}, [])["level"], "low")
        self.assertEqual(assess_confidence("chat", {"passed": True}, [])["level"], "low")

    def test_failed_self_check_forces_low(self):
        self.assertEqual(assess_confidence("structured", {"passed": False}, [])["level"], "low")


class TableTests(unittest.TestCase):
    def test_builds_rows_with_report_and_page(self):
        results = [{
            "tool": "search_well_data", "status": "completed",
            "results": [{"resolved_section": "Section Mill", "matches": [
                {"raw_values": {"MD TOP (FT)": "13,932", "column_1": ""},
                 "source_document": "r.pdf", "page_number": 2},
            ]}],
        }]
        table = build_table(results)
        self.assertEqual(table["columns"], ["MD TOP (FT)", "Report", "Page"])
        self.assertEqual(table["rows"], [["13,932", "r.pdf", 2]])

    def test_no_table_without_matches(self):
        results = [{"tool": "search_well_data", "status": "completed",
                    "results": [{"resolved_section": "Section Mill", "matches": []}]}]
        self.assertIsNone(build_table(results))


if __name__ == "__main__":
    unittest.main()


class FollowupAndTraceTests(unittest.TestCase):
    OVERVIEW = {
        "section_stats": [
            {"section": "Section Mill", "count": 19, "median_md_top": 5800},
            {"section": "PBR", "count": 21, "median_md_top": None},
        ],
        "starter_questions": ["Summarize this report", "What is the well name?"],
    }

    def table_results(self, filters):
        return [{
            "tool": "search_well_data", "status": "completed",
            "results": [{
                "resolved_section": "Section Mill", "filters": filters, "count": 6,
                "section_total": 19,
                "matches": [{"raw_values": {"MD TOP (FT)": "13,932"}, "page_number": 2}],
            }],
        }]

    def test_followups_never_repeat_the_question_just_asked(self):
        from agent.extras import build_followups
        results = self.table_results([{"field": "md_top_ft"}])
        # build_followups reads payload["filters"] truthiness, not its content
        questions = build_followups("List all Section Mill entries", results, self.OVERVIEW)
        self.assertNotIn("List all Section Mill entries", questions)
        self.assertLessEqual(len(questions), 3)
        self.assertIn("How many PBR entries are there?", questions)

    def test_followups_fall_back_to_overview_starters(self):
        from agent.extras import build_followups
        questions = build_followups("hello", [], self.OVERVIEW)
        self.assertEqual(questions, ["Summarize this report", "What is the well name?"])

    def test_trace_describes_table_and_passages(self):
        from agent.extras import build_trace
        results = self.table_results([]) + [{
            "tool": "search_knowledge", "status": "completed",
            "results": [{"matches": [{
                "text": "some  passage text", "source_document": "r.pdf", "page_number": 4,
                "section": "Overview", "rerank_score": 7.26,
            }]}],
        }]
        trace = build_trace(results, "structured")
        self.assertEqual(trace["table"]["section"], "Section Mill")
        self.assertEqual(trace["passages"][0]["score"], 7.3)
        self.assertEqual(trace["passages"][0]["snippet"], "some passage text")
        self.assertEqual(trace["tools"], ["Table search", "Passage search"])
