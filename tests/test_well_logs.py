import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import well_logs
from server import app

FIXTURE = Path(__file__).parent / "fixtures" / "49-005-30258.las"


class WellLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(well_logs, "LOGS_DIR", Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)
        well_logs._cache.clear()
        self.content = FIXTURE.read_bytes()

    def test_parses_header_curves_and_rows(self):
        data = well_logs.parse_las(self.content)
        self.assertEqual(data["well"]["WELL"], "#36-16 State")
        self.assertEqual([c["mnemonic"] for c in data["curves"]], ["DEPT", "DT", "RESD", "SP", "GR"])
        self.assertEqual(len(data["rows"]), 235)
        self.assertEqual(data["depth_unit"], "ft")
        self.assertEqual(data["curves"][1]["description"], "SONIC DELTA-T")

    def test_null_values_become_none(self):
        text = self.content.decode().replace("10181.0000     59.9000", "10181.0000   -999.2500", 1)
        data = well_logs.parse_las(text)
        self.assertIsNone(data["rows"][1][1])

    def test_rejects_non_las(self):
        with self.assertRaises(well_logs.LasError):
            well_logs.parse_las("this is not a log")
        with self.assertRaises(well_logs.LasError):
            well_logs.save_las("notes.txt", self.content)

    def test_value_at_depth_is_exact(self):
        well_logs.save_las("a.las", self.content)
        message, name = well_logs.answer_question("what is the gamma ray at 10250 ft?")
        self.assertIn("GR = 100 GAPI", message)
        self.assertEqual(name, "a.las")

    def test_highest_resistivity(self):
        well_logs.save_las("a.las", self.content)
        message, _ = well_logs.answer_question("where is the resistivity highest in the log?")
        self.assertIn("highest 2,113 at 10,302", message)

    def test_interval_average(self):
        well_logs.save_las("a.las", self.content)
        message, _ = well_logs.answer_question("average GR from 10300 to 10350")
        self.assertIn("average 20.02 over 51 samples", message)

    def test_flags_zero_run(self):
        well_logs.save_las("a.las", self.content)
        message, _ = well_logs.answer_question("any data quality problems in the log?")
        self.assertIn("GR reads exactly 0 from 10,400 to 10,414", message)

    def test_report_questions_are_not_hijacked(self):
        well_logs.save_las("a.las", self.content)
        self.assertIsNone(well_logs.answer_question("what does the report say about gamma ray on page 324?"))
        self.assertIsNone(well_logs.answer_question("who reported the injury incident?"))
        self.assertIsNone(well_logs.answer_question("tell me about the casing"))

    def test_chat_on_a_log_answers_everything_from_that_log(self):
        well_logs.save_las("a.las", self.content)
        payload = well_logs.reply_payload("hello, what can you tell me?", "a.las")
        self.assertIn("a.las", payload["message"])
        self.assertIn("Curves:", payload["message"])
        self.assertIn("highest 155", well_logs.reply_payload("where is GR highest", "a.las")["message"])

    def test_chat_on_a_report_never_uses_logs(self):
        well_logs.save_las("a.las", self.content)
        self.assertIsNone(well_logs.reply_payload("gamma ray at 10250 ft in the log", "Report.pdf"))

    def test_chat_on_a_missing_log_falls_through(self):
        self.assertIsNone(well_logs.reply_payload("anything", "gone.las"))

    def test_no_logs_means_no_answer(self):
        self.assertIsNone(well_logs.answer_question("gamma ray at 10250 ft in the log"))

    def test_different_content_same_name_refused(self):
        well_logs.save_las("a.las", self.content)
        other = self.content.replace(b"Cramer Oil", b"Other Oil")
        with self.assertRaises(FileExistsError):
            well_logs.save_las("a.las", other)

    def test_api_upload_chart_and_chat(self):
        client = TestClient(app)
        response = client.post("/api/logs", files={"file": ("a.las", self.content)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(client.get("/api/logs").json()["logs"][0]["samples"], 235)
        chart = client.get("/api/logs/a.las").json()
        self.assertEqual(len(chart["depth"]), 235)
        self.assertEqual([c["mnemonic"] for c in chart["curves"]], ["DT", "RESD", "SP", "GR"])
        self.assertEqual(client.post("/api/logs", files={"file": ("bad.las", b"nope")}).status_code, 422)
        self.assertEqual(client.get("/api/logs/missing.las").status_code, 404)
        chat = client.post("/api/chat", json={
            "chat_id": "11111111-1111-1111-1111-111111111111",
            "messages": [{"role": "user", "content": "SP at 10,400 in the log"}],
            "mode": "smart",
        })
        self.assertEqual(chat.status_code, 200, chat.text)
        self.assertIn("SP = 66.7 MV", chat.json()["message"])


class WellLogCsvTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.old = well_logs.LOGS_DIR
        well_logs.LOGS_DIR = Path(self.tmp.name)
        well_logs.save_las("fx.las", FIXTURE.read_bytes())

    def tearDown(self):
        well_logs.LOGS_DIR = self.old
        self.tmp.cleanup()

    def test_csv_has_header_and_every_sample(self):
        lines = well_logs.csv_text("fx.las").strip().splitlines()
        self.assertGreater(len(lines), 100)
        self.assertEqual(lines[0].split(",")[0].split(" ")[0], well_logs.load("fx.las")["curves"][0]["mnemonic"])
        self.assertEqual(len(lines) - 1, len(well_logs.load("fx.las")["rows"]))

    def test_csv_depth_window(self):
        rows = well_logs.load("fx.las")["rows"]
        low, high = rows[10][0], rows[20][0]
        lines = well_logs.csv_text("fx.las", low, high).strip().splitlines()
        depths = [float(line.split(",")[0]) for line in lines[1:]]
        self.assertTrue(depths and all(low <= d <= high for d in depths))


if __name__ == "__main__":
    unittest.main()
