"""Settings lookup, alerts from the MCP server, and alert flushing for the installed package."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import envfile
from alerts import dispatch
from integrations.mcp.worker import BackgroundWorker
from well_reports_mcp import server

BAD_ROW = {"section": "Perforation", "page_number": 4, "record_name": "1,049", "source_document": "R.pdf",
           "data": {"md_top_ft": 5000, "md_base_ft": 3000}}
GOOD_ROW = {"section": "Perforation", "page_number": 4, "record_name": "x", "source_document": "R.pdf",
            "data": {"md_top_ft": 1000, "md_base_ft": 3000}}


class EnvFileTests(unittest.TestCase):
    def _load(self, env_file_text, existing=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.env"
            path.write_text(env_file_text, encoding="utf-8")
            env = {"WELL_ENV_FILE": str(path), **(existing or {})}
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("WR_TEST_KEY", None) if "WR_TEST_KEY" not in (existing or {}) else None
                envfile._loaded = False
                envfile.load()
                return os.environ.get("WR_TEST_KEY")

    def test_well_env_file_is_read(self):
        self.assertEqual(self._load("# comment\nWR_TEST_KEY='abc'\n"), "abc")

    def test_real_environment_wins_over_the_file(self):
        self.assertEqual(self._load("WR_TEST_KEY=from-file\n", {"WR_TEST_KEY": "from-env"}), "from-env")

    def test_user_data_folder_is_searched_after_the_explicit_file(self):
        paths = envfile.env_paths()
        self.assertEqual(paths[-1], envfile._PACKAGE_ENV)
        self.assertIn(".env", [p.name for p in paths])

    def tearDown(self):
        envfile._loaded = False


class ShownRowAlertTests(unittest.TestCase):
    def test_bad_row_is_alerted_once_through_slack_and_github(self):
        with mock.patch.object(dispatch.slack, "submit") as slack, mock.patch.object(dispatch.github, "submit") as github:
            findings = dispatch.check_shown_records("R.pdf", [BAD_ROW, GOOD_ROW])
        self.assertEqual(len(findings), 1)
        slack.assert_called_once()
        github.assert_called_once()
        self.assertEqual(slack.call_args.args[2], "answer")

    def test_clean_rows_send_nothing(self):
        with mock.patch.object(dispatch.slack, "submit") as slack, mock.patch.object(dispatch.github, "submit") as github:
            self.assertEqual(dispatch.check_shown_records("R.pdf", [GOOD_ROW]), [])
        slack.assert_not_called()
        github.assert_not_called()

    def test_a_failing_check_never_raises(self):
        with mock.patch.object(dispatch.rules, "check_records", side_effect=RuntimeError("boom")):
            self.assertEqual(dispatch.check_shown_records("R.pdf", [BAD_ROW]), [])


class SwitchTests(unittest.TestCase):
    ENV = {"SLACK_BOT_TOKEN": "xoxb-test", "SLACK_CHANNEL_ID": "C1", "SLACK_MCP_COMMAND": "python"}

    def test_slack_is_on_by_default_and_can_be_switched_off(self):
        from integrations import slack
        with mock.patch.dict(os.environ, self.ENV, clear=False):
            os.environ.pop("SLACK_ALERTS", None)
            self.assertTrue(slack.enabled())
            os.environ["SLACK_ALERTS"] = "off"
            self.assertFalse(slack.enabled())
            self.assertIn("switched off", slack.status())
            self.assertIsNone(slack.submit("R.pdf", [BAD_ROW], "answer"))

    def test_github_needs_its_switch(self):
        from integrations import github
        env = {"GITHUB_PERSONAL_ACCESS_TOKEN": "t", "GITHUB_REPO": "o/r", "GITHUB_MCP_COMMAND": "python"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ["GITHUB_ISSUES"] = "off"
            self.assertFalse(github.enabled())
            os.environ["GITHUB_ISSUES"] = "on"
            self.assertTrue(github.enabled())


class McpWarningTests(unittest.TestCase):
    def _call(self, rows):
        result = {"found": True, "matches": rows, "section_total": len(rows), "resolved_section": "Perforation"}
        docs = [{"source_name": "R.pdf", "present_sections": ["Perforation"]}]
        with mock.patch.object(server, "_indexed_reports", return_value=docs), \
                mock.patch.object(server.well_data_search, "search_structured_data", return_value=result), \
                mock.patch.object(dispatch.slack, "submit") as slack, mock.patch.object(dispatch.github, "submit"):
            return server.get_table_rows("R.pdf", "perforations"), slack

    def test_bad_rows_come_back_with_a_warning_and_trigger_an_alert(self):
        out, slack = self._call([BAD_ROW])
        self.assertIn("shallower", out["data_quality_warnings"][0]["message"])
        slack.assert_called_once()

    def test_clean_rows_have_no_warning(self):
        out, slack = self._call([GOOD_ROW])
        self.assertNotIn("data_quality_warnings", out)
        slack.assert_not_called()


class DrainTests(unittest.TestCase):
    def test_drain_waits_for_queued_jobs(self):
        done = []
        worker = BackgroundWorker(lambda: (time.sleep(0.3), done.append(1)))
        worker.submit()
        self.assertTrue(worker.drain(timeout=5))
        self.assertEqual(done, [1])

    def test_drain_gives_up_after_the_timeout(self):
        worker = BackgroundWorker(lambda: time.sleep(1.5))
        worker.submit()
        self.assertFalse(worker.drain(timeout=0.2))
        worker.drain(timeout=5)


if __name__ == "__main__":
    unittest.main()


class UiSwitchTests(unittest.TestCase):
    ENV = {"SLACK_BOT_TOKEN": "xoxb-test", "SLACK_CHANNEL_ID": "C1", "SLACK_MCP_COMMAND": "python",
           "GITHUB_PERSONAL_ACCESS_TOKEN": "t", "GITHUB_REPO": "o/r", "GITHUB_MCP_COMMAND": "python"}

    def setUp(self):
        from integrations import switches
        self.switches = switches
        patcher = mock.patch.dict(os.environ, self.ENV, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._remove_file)
        self._remove_file()
        os.environ.pop("SLACK_ALERTS", None)
        os.environ["GITHUB_ISSUES"] = "off"

    def _remove_file(self):
        try:
            self.switches._path().unlink()
        except OSError:
            pass

    def test_the_apps_choice_beats_the_env_setting_both_ways(self):
        from integrations import github, slack
        self.assertTrue(slack.enabled())
        self.switches.set("slack", False)
        self.assertFalse(slack.enabled())
        self.assertFalse(github.enabled())
        self.switches.set("github", True)
        self.assertTrue(github.enabled())

    def test_no_stored_choice_falls_back_to_env(self):
        self.assertIsNone(self.switches.get("slack"))

    def test_a_damaged_file_is_ignored(self):
        path = self.switches._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.switches.get("slack"))
        self.switches.set("slack", False)  # and it repairs itself
        self.assertIs(self.switches.get("slack"), False)

    def test_registry_reports_the_switch(self):
        from integrations import registry
        self.assertFalse(registry.set_switch("slack", False)["switch_on"])
        slack = next(item for item in registry.overview() if item["id"] == "slack")
        self.assertFalse(slack["switch_on"])
        self.assertFalse(slack["active"])
        with self.assertRaises(KeyError):
            registry.set_switch("nope", True)

    def test_api_endpoint(self):
        from fastapi.testclient import TestClient
        import server
        client = TestClient(server.app)
        reply = client.post("/api/integrations/slack/switch", json={"on": False})
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(reply.json()["switch_on"])
        self.assertTrue(client.post("/api/integrations/slack/switch", json={"on": True}).json()["switch_on"])
        self.assertEqual(client.post("/api/integrations/nope/switch", json={"on": True}).status_code, 404)
        self.assertEqual(client.post("/api/integrations/slack/switch", json={}).status_code, 422)


class ApprovalTests(unittest.TestCase):
    ENV = {"SLACK_BOT_TOKEN": "xoxb-test", "SLACK_CHANNEL_ID": "C1", "SLACK_MCP_COMMAND": "python"}
    FINDING = {"fingerprint": "fp-approval-1", "rule": "depth_order", "message": "base shallower than top",
               "section": "Perforation", "page_number": 4, "record_name": "r", "source_document": "R.pdf"}

    def setUp(self):
        from integrations import approvals, switches
        self.approvals = approvals
        patcher = mock.patch.dict(os.environ, self.ENV, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("SLACK_ALERTS", None)
        for name in ("integration_switches.json", "pending_alerts.json"):
            self.addCleanup(self._remove, name)
            self._remove(name)

    def _remove(self, name):
        from rag import settings
        try:
            (Path(settings.EXTRACTED_DATA_DIR) / name).unlink()
        except OSError:
            pass

    def test_default_sends_straight_away(self):
        from integrations import slack
        with mock.patch.object(slack._worker, "submit") as submit:
            slack.submit("R.pdf", [self.FINDING], "answer")
        submit.assert_called_once()
        self.assertEqual(self.approvals.pending(), [])

    def test_ask_mode_holds_then_send_releases(self):
        from integrations import slack
        self.approvals.set_required(True)
        with mock.patch.object(slack._worker, "submit") as submit:
            slack.submit("R.pdf", [self.FINDING], "answer")
            slack.submit("R.pdf", [self.FINDING], "answer")  # same row: not asked twice
            submit.assert_not_called()
            waiting = self.approvals.pending()
            self.assertEqual(len(waiting), 1)
            self.assertIsNotNone(self.approvals.approve(waiting[0]["id"]))
            submit.assert_called_once()
        self.assertEqual(self.approvals.pending(), [])
        self.assertIsNone(self.approvals.approve("gone"))

    def test_dismiss_drops_it_and_never_asks_again(self):
        from alerts import store
        from integrations import slack
        self.approvals.set_required(True)
        slack.submit("R.pdf", [self.FINDING], "answer")
        waiting = self.approvals.pending()
        with mock.patch.object(store, "mark_sent") as mark:
            self.approvals.dismiss(waiting[0]["id"])
        mark.assert_called_once()
        self.assertEqual(self.approvals.pending(), [])

    def test_api(self):
        from fastapi.testclient import TestClient
        import server
        client = TestClient(server.app)
        self.assertTrue(client.post("/api/alerts/approval", json={"on": True}).json()["ask"])
        self.assertEqual(client.post("/api/alerts/pending/nope/send").status_code, 404)
        self.assertEqual(client.post("/api/alerts/pending/nope/dismiss").status_code, 404)
        self.assertFalse(client.post("/api/alerts/approval", json={"on": False}).json()["ask"])


class CliSettingsTests(unittest.TestCase):
    def test_set_replaces_a_commented_line_and_appends_new_ones(self):
        from well_reports_mcp import cli
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.env"
            path.write_text("# SLACK_ALERTS=off\nOTHER=1\n", encoding="utf-8")
            cli._set_setting(path, "SLACK_ALERTS", "on")
            cli._set_setting(path, "NEW_KEY", "x")
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(), ["SLACK_ALERTS=on", "OTHER=1", "NEW_KEY=x"])


class ConfigEditTests(unittest.TestCase):
    def test_creates_the_file_and_opens_the_editor_without_a_hardcoded_path(self):
        from well_reports_mcp import cli
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "sub" / "settings.env"
            with mock.patch("subprocess.Popen") as popen,                     mock.patch.dict(os.environ, {"WELL_ENV_FILE": str(target), "EDITOR": "myeditor"}, clear=False):
                self.assertEqual(cli.main(["config", "edit"]), 0)
            self.assertTrue(target.is_file())
            self.assertIn("SLACK_BOT_TOKEN", target.read_text(encoding="utf-8"))
            self.assertEqual(popen.call_args.args[0], ["myeditor", str(target)])

    def test_reports_the_path_when_no_editor_can_start(self):
        from well_reports_mcp import cli
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "s.env"
            with mock.patch("subprocess.Popen", side_effect=OSError),                     mock.patch.dict(os.environ, {"WELL_ENV_FILE": str(target), "EDITOR": "x"}, clear=False):
                self.assertEqual(cli.main(["config", "edit"]), 1)

