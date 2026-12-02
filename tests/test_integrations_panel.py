import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from integrations import registry

HERE = Path(__file__).parent


class ConnectedToolsTests(unittest.TestCase):
    def setUp(self):
        log = tempfile.NamedTemporaryFile(delete=False, suffix=".log")
        log.close()
        self.addCleanup(os.unlink, log.name)
        patcher = mock.patch.dict(os.environ, {
            "SLACK_BOT_TOKEN": "xoxb-secret-value", "SLACK_TEAM_ID": "T1", "SLACK_CHANNEL_ID": "C1",
            "SLACK_MCP_COMMAND": sys.executable, "SLACK_MCP_ARGS": json.dumps([str(HERE / "fake_slack_mcp.py")]),
            "SLACK_FAKE_LOG": log.name,
            "GITHUB_ISSUES": "off", "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_secret_value", "GITHUB_REPO": "me/demo",
            "GITHUB_MCP_COMMAND": sys.executable, "GITHUB_MCP_ARGS": json.dumps([str(HERE / "fake_github_mcp.py")]),
            "GITHUB_FAKE_LOG": log.name,
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log = log.name

    def test_overview_lists_both_services_without_secrets(self):
        services = {item["id"]: item for item in registry.overview()}
        self.assertEqual(set(services), {"slack", "github"})
        self.assertTrue(services["slack"]["active"])
        self.assertFalse(services["github"]["active"])        # switched off, but can still be checked
        self.assertTrue(services["github"]["can_check"])
        self.assertNotIn("secret", json.dumps(services))

    def test_check_connects_lists_tools_and_names_the_ones_we_use(self):
        result = registry.check("slack")
        self.assertTrue(result["connected"])
        self.assertIn("slack_post_message", [tool["name"] for tool in result["tools"]])
        self.assertEqual(result["uses"], [{"action": "Post an alert", "tool": "slack_post_message"}])
        github = registry.check("github")
        self.assertEqual({u["action"]: u["tool"] for u in github["uses"]},
                         {"Open an issue": "create_issue", "Comment on an issue": "add_issue_comment"})

    def test_checking_never_sends_anything(self):
        registry.check("slack")
        registry.check("github")
        self.assertEqual(Path(self.log).read_text(encoding="utf-8"), "")

    def test_a_server_that_cannot_start_reports_why(self):
        with mock.patch.dict(os.environ, {"SLACK_MCP_ARGS": json.dumps(["no_such_server.py"])}):
            result = registry.check("slack")
        self.assertFalse(result["connected"])
        self.assertTrue(result["error"])

    def test_missing_setup_is_explained(self):
        with mock.patch.dict(os.environ, {"SLACK_BOT_TOKEN": ""}):
            result = registry.check("slack")
        self.assertFalse(result["connected"])
        self.assertIn("SLACK_BOT_TOKEN", result["error"])

    def test_unknown_service(self):
        with self.assertRaises(KeyError):
            registry.check("nope")
