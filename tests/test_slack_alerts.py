import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from alerts import rules as anomalies, store as alert_store
from integrations import slack as slack_alerts
from integrations.mcp import McpError, SendGuard, find_parameter, pick_tool

FAKE_SERVER = str(Path(__file__).parent / "fake_slack_mcp.py")


def row(name="Mill", **data):
    return {"section": "Section Mill", "page_number": 2, "record_name": name,
            "source_document": "r.pdf", "data": data}


class AnomalyRuleTests(unittest.TestCase):
    def test_base_shallower_than_top_is_flagged(self):
        found = anomalies.check_records([row(md_top_ft=5800, md_base_ft=3200)], "r.pdf")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["rule"], "depth_order")
        self.assertIn("3,200", found[0]["message"])
        self.assertIn("5,800", found[0]["message"])

    def test_normal_equal_and_non_numeric_values_are_not_flagged(self):
        rows = [
            row(md_top_ft=100, md_base_ft=200),
            row(md_top_ft=5800, md_base_ft=5800),   # equal is allowed
            row(md_top_ft=9553, md_base_ft="-"),    # dash is not a number
            row(md_top_ft=None, md_base_ft=12),
            row(remove_cement=None),                # empty cells are NOT an alert
        ]
        self.assertEqual(anomalies.check_records(rows, "r.pdf"), [])

    def test_tvd_and_negative_depths_are_flagged(self):
        found = anomalies.check_records(
            [row(tvd_top_ft=900, tvd_base_ft=100), row(md_top_ft=-5, md_base_ft=10)], "r.pdf")
        self.assertEqual({item["rule"] for item in found}, {"depth_order", "negative_depth"})

    def test_identical_repeated_rows_give_one_finding(self):
        same = row(md_top_ft=5800, md_base_ft=3200)
        self.assertEqual(len(anomalies.check_records([same, dict(same)], "r.pdf")), 1)


class MessageFormatTests(unittest.TestCase):
    def test_message_names_report_page_and_never_asks_the_question(self):
        finding = anomalies.check_records([row("Liner", md_top_ft=5800, md_base_ft=3200)], "r.pdf")
        text = slack_alerts.format_message("r.pdf", finding, "answer")
        self.assertIn("r.pdf", text)
        self.assertIn("p. 2", text)
        self.assertIn("Liner", text)
        self.assertIn("source page", text)


class ToolDiscoveryTests(unittest.TestCase):
    def tools(self, *names):
        return [SimpleNamespace(name=n, inputSchema={"properties": {"channel": {}, "message": {}}}) for n in names]

    def test_picks_the_post_message_tool_and_its_own_argument_names(self):
        tools = self.tools("list_channels", "slack_post_message", "slack_reply_to_thread")
        tool = pick_tool(tools, "", slack_alerts._TOOL_PATTERNS)
        self.assertEqual(tool.name, "slack_post_message")
        self.assertEqual(find_parameter(tool, lambda key: "channel" in key, "channel_id"), "channel")
        self.assertEqual(find_parameter(tool, lambda key: key in ("text", "message"), "text"), "message")
        self.assertEqual(find_parameter(tool, lambda key: key == "nothing", "fallback"), "fallback")

    def test_unknown_configured_tool_is_an_error(self):
        with self.assertRaises(McpError):
            pick_tool(self.tools("a"), "missing_tool", slack_alerts._TOOL_PATTERNS)

    def test_other_services_reuse_the_same_picker(self):
        tools = self.tools("search_issues", "create_issue", "update_issue")
        self.assertEqual(pick_tool(tools, "", [(("create", "issue"), ())]).name, "create_issue")


class SendGuardTests(unittest.TestCase):
    def test_window_limit_and_cooldown(self):
        guard = SendGuard(max_messages=2, window_seconds=600, cooldown_seconds=60)
        self.assertTrue(guard.allowed())
        guard.succeeded()
        guard.succeeded()
        self.assertFalse(guard.allowed())
        guard.reset()
        self.assertTrue(guard.allowed())
        guard.failed()
        self.assertFalse(guard.allowed())


class EndToEndOverMcpTests(unittest.TestCase):
    """Runs the real MCP client against a fake Slack MCP server over stdio."""

    def setUp(self):
        self.log = tempfile.NamedTemporaryFile(delete=False, suffix=".log")
        self.log.close()
        patcher = mock.patch.dict(os.environ, {
            "SLACK_BOT_TOKEN": "xoxb-test", "SLACK_TEAM_ID": "T1", "SLACK_CHANNEL_ID": "C123",
            "SLACK_MCP_COMMAND": sys.executable, "SLACK_MCP_ARGS": json.dumps([FAKE_SERVER]),
            "SLACK_FAKE_LOG": self.log.name,
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.unlink, self.log.name)
        slack_alerts.reset_state()
        with alert_store.connect() as connection:
            connection.execute("DROP TABLE IF EXISTS alerts_delivery")

    def sent(self):
        text = Path(self.log.name).read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    def finding(self, name="Mill", top=5800, base=3200):
        return anomalies.check_records([row(name, md_top_ft=top, md_base_ft=base)], "r.pdf")

    def test_alert_is_posted_to_the_channel_through_mcp(self):
        self.assertTrue(slack_alerts.enabled())
        self.assertTrue(slack_alerts.submit("r.pdf", self.finding(), "upload").wait(60))
        messages = self.sent()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["channel_id"], "C123")
        self.assertIn("3,200", messages[0]["text"])

    def test_the_same_bad_row_is_only_alerted_once(self):
        slack_alerts.submit("r.pdf", self.finding(), "upload").wait(60)
        slack_alerts.submit("r.pdf", self.finding(), "answer").wait(60)
        self.assertEqual(len(self.sent()), 1)

    def test_rate_limit_holds_back_extra_messages_without_losing_them(self):
        with mock.patch.object(slack_alerts._guard, "max_messages", 1):
            slack_alerts.submit("r.pdf", self.finding("A"), "answer").wait(60)
            second = self.finding("B", 900, 100)
            slack_alerts.submit("r.pdf", second, "answer").wait(60)
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(len(alert_store.unsent(second)), 1)  # still pending, not lost

    def test_failed_send_never_raises_and_is_retried_later(self):
        finding = self.finding("C", 700, 100)
        with mock.patch.dict(os.environ, {"SLACK_MCP_ARGS": json.dumps(["no_such_server.py"])}):
            slack_alerts.submit("r.pdf", finding, "answer").wait(60)
        self.assertEqual(self.sent(), [])
        self.assertEqual(len(alert_store.unsent(finding)), 1)

    def test_disabled_without_configuration(self):
        with mock.patch.dict(os.environ, {"SLACK_BOT_TOKEN": ""}):
            self.assertFalse(slack_alerts.enabled())
            self.assertIsNone(slack_alerts.submit("r.pdf", self.finding(), "answer"))


if __name__ == "__main__":
    unittest.main()


class WellboreRuleTests(unittest.TestCase):
    def rows(self, *items):
        return [{"section": s, "page_number": 2, "record_name": n, "data": d} for s, n, d in items]

    def rules(self, records):
        return sorted(f["rule"] for f in anomalies.check_records(records, "r.pdf"))

    def test_pipe_larger_than_hole_and_cement_top_below_shoe(self):
        records = self.rows(("Hole Casing Data", "x", {"string_size_in": 30, "hole_size_in": 24, "md_top_ft": 0, "md_base_ft": 1000, "toc_ft": 1500}))
        self.assertEqual(self.rules(records), ["cement_top_below_shoe", "string_larger_than_hole"])

    def test_tvd_deeper_than_md_is_flagged(self):
        records = self.rows(("Casing Punch", "p", {"md_top_ft": 100, "md_base_ft": 200, "tvd_top_ft": 150, "tvd_base_ft": 180}))
        self.assertEqual(self.rules(records), ["tvd_exceeds_md"])

    def test_perforation_and_plug_below_deepest_casing(self):
        records = self.rows(
            ("Hole Casing Data", "c", {"md_top_ft": 0, "md_base_ft": 5000}),
            ("Perforation", "p", {"md_top_ft": 5200, "md_base_ft": 5300}),
            ("Solid Plug", "g", {"md_top_ft": 4000, "md_base_ft": 4200}),
        )
        found = anomalies.check_records(records, "r.pdf")
        self.assertEqual([f["rule"] for f in found], ["below_deepest_casing"])
        self.assertIn("check it is open hole", found[0]["message"])

    def test_overlapping_perforations_but_not_touching_or_separate_ones(self):
        records = self.rows(
            ("Perforation", "a", {"md_top_ft": 1000, "md_base_ft": 2000}),
            ("Perforation", "b", {"md_top_ft": 1500, "md_base_ft": 2500}),
            ("Perforation", "c", {"md_top_ft": 2500, "md_base_ft": 3000}),  # touches b: fine
            ("Perforation", "d", {"md_top_ft": 4000, "md_base_ft": 4100}),
        )
        self.assertEqual(self.rules(records), ["overlapping_perforations"])

    def test_normal_wellbore_has_no_findings(self):
        records = self.rows(
            ("Hole Casing Data", "c", {"string_size_in": 24, "hole_size_in": 28, "md_top_ft": 30, "md_base_ft": 1000, "toc_ft": 500}),
            ("Perforation", "p", {"md_top_ft": 100, "md_base_ft": 900}),
        )
        self.assertEqual(self.rules(records), [])
