import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alerts import rules, store
from integrations import github

FAKE_SERVER = str(Path(__file__).parent / "fake_github_mcp.py")


def findings(count=1, start=0):
    rows = [{"section": "Section Mill", "page_number": 2, "record_name": f"Mill {start + i}",
             "source_document": "r.pdf", "data": {"md_top_ft": 5800 + i, "md_base_ft": 3200}}
            for i in range(count)]
    return rules.check_records(rows, "r.pdf")


class FormatTests(unittest.TestCase):
    def test_issue_lists_only_the_first_rows_and_counts_the_rest(self):
        title, body = github.format_issue("r.pdf", findings(30))
        self.assertIn("30 issues", title)
        self.assertEqual(body.count("| Section Mill |"), github.MAX_ROWS_IN_ISSUE)
        self.assertIn("and 5 more", body)

    def test_a_flood_of_findings_points_at_table_extraction(self):
        _, body = github.format_issue("r.pdf", findings(github.FLOOD_THRESHOLD))
        self.assertIn("misread", body)


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.log = tempfile.NamedTemporaryFile(delete=False, suffix=".log")
        self.log.close()
        patcher = mock.patch.dict(os.environ, {
            "GITHUB_ISSUES": "on", "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_test", "GITHUB_REPO": "me/demo",
            "GITHUB_MCP_COMMAND": sys.executable, "GITHUB_MCP_ARGS": json.dumps([FAKE_SERVER]),
            "GITHUB_FAKE_LOG": self.log.name,
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.unlink, self.log.name)
        github.reset_state()
        with store.connect() as connection:
            for table in ("alerts_delivery", "alert_issues"):
                connection.execute(f"DROP TABLE IF EXISTS {table}")

    def calls(self):
        text = Path(self.log.name).read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    def test_one_issue_for_an_upload_with_many_findings(self):
        self.assertTrue(github.submit("r.pdf", findings(40), "upload").wait(90))
        calls = self.calls()
        self.assertEqual([c["action"] for c in calls], ["create"])
        self.assertEqual((calls[0]["owner"], calls[0]["repo"]), ("me", "demo"))
        self.assertEqual(calls[0]["labels"], [github.LABEL])
        self.assertEqual(store.issue_for("r.pdf"), 100)

    def test_later_findings_are_a_comment_on_the_same_issue(self):
        github.submit("r.pdf", findings(2), "upload").wait(90)
        github.reset_state()
        github.submit("r.pdf", findings(2, start=10), "answer").wait(90)
        self.assertEqual([c["action"] for c in self.calls()], ["create", "comment"])
        self.assertEqual(self.calls()[1]["issue_number"], 100)

    def test_the_same_findings_are_never_sent_twice(self):
        github.submit("r.pdf", findings(2), "upload").wait(90)
        github.submit("r.pdf", findings(2), "answer").wait(90)
        self.assertEqual(len(self.calls()), 1)

    def test_rate_limit_holds_back_without_losing_findings(self):
        github.submit("r.pdf", findings(1), "upload").wait(90)
        github.submit("r.pdf", findings(1, 5), "answer").wait(90)
        third = findings(1, 9)
        github.submit("r.pdf", third, "answer").wait(90)   # over 2 per window
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(len(store.unsent(third, "github")), 1)

    def test_failure_is_retried_later(self):
        sample = findings(1)
        with mock.patch.dict(os.environ, {"GITHUB_MCP_ARGS": json.dumps(["no_such_server.py"])}):
            github.submit("r.pdf", sample, "upload").wait(90)
        self.assertEqual(self.calls(), [])
        self.assertEqual(len(store.unsent(sample, "github")), 1)

    def test_off_unless_switched_on(self):
        with mock.patch.dict(os.environ, {"GITHUB_ISSUES": "off"}):
            self.assertFalse(github.enabled())
            self.assertIsNone(github.submit("r.pdf", findings(1), "upload"))

    def test_slack_and_github_track_delivery_separately(self):
        sample = findings(1)
        store.mark_sent(sample, "slack")
        self.assertEqual(store.unsent(sample, "slack"), [])
        self.assertEqual(len(store.unsent(sample, "github")), 1)
