import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from server import app


class ChatApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_chat_route_returns_agent_plan_and_check(self):
        plan = [{"task": "Calculate", "tool": "calculate", "status": "completed"}]
        check = {"passed": True, "missing": []}
        with patch(
            "server.chat_response",
            return_value=(200, {
                "message": "Result: 4",
                "plan": plan,
                "self_check": check,
            }),
        ):
            response = self.client.post("/api/chat", json={
                "chat_id": str(uuid4()),
                "messages": [{"role": "user", "content": "2 + 2"}],
            })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["plan"], plan)
        self.assertEqual(response.json()["self_check"], check)
        self.assertEqual(response.json()["message"], "Result: 4")

    def test_invalid_chat_id_is_rejected(self):
        response = self.client.post("/api/chat", json={
            "chat_id": "not-a-uuid",
            "messages": [{"role": "user", "content": "Hi"}],
        })
        self.assertEqual(response.status_code, 422)

    def test_upload_route_indexes_pdf_or_docx_through_shared_pipeline(self):
        with patch("server.store_uploaded_document", return_value={
            "status": "saved", "path": "documents/report.pdf", "source_document": "report.pdf",
        }) as save, patch("server.ingest_document", return_value={"status": "indexed"}) as ingest, \
                patch("server.set_active_document") as set_active:
            response = self.client.post(
                "/api/documents", files={"file": ("report.pdf", b"%PDF-1.4 test", "application/pdf")}
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["indexing"], {"status": "indexed"})
        save.assert_called_once()
        ingest.assert_called_once_with("documents/report.pdf")
        set_active.assert_called_once_with("documents/report.pdf")

    def test_upload_route_warns_and_does_not_overwrite_duplicate_name(self):
        with patch("server.store_uploaded_document", return_value={
            "status": "duplicate_name", "message": "A different report already exists.",
        }), patch("server.ingest_document") as ingest:
            response = self.client.post(
                "/api/documents", files={"file": ("report.pdf", b"%PDF-1.4 test", "application/pdf")}
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "A different report already exists.")
        ingest.assert_not_called()

    def test_upload_route_ensures_identical_existing_file_is_indexed(self):
        with patch("server.store_uploaded_document", return_value={
            "status": "already_exists", "source_document": "report.pdf",
        }), patch("server.ingest_document", return_value={"status": "already_indexed"}) as ingest, \
                patch("server.set_active_document") as set_active:
            response = self.client.post(
                "/api/documents", files={"file": ("report.pdf", b"%PDF-1.4 test", "application/pdf")}
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["indexing"]["status"], "already_indexed")
        ingest.assert_called_once()
        set_active.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class WarmAndBootstrapApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_warm_does_nothing_when_gemini_is_not_the_provider(self):
        self.assertEqual(self.client.post("/api/warm").json(), {"warmed": False})  # tests run with LLM_PROVIDER=ollama

    def test_warm_pings_gemini_once_and_is_throttled(self):
        import server
        server._last_warm[0] = 0.0
        pings = []
        with patch("server.resolve_provider", return_value="gemini"), \
                patch("server._ping_gemini", lambda: pings.append(1)):
            first = self.client.post("/api/warm").json()
            second = self.client.post("/api/warm").json()
        self.assertEqual((first, second), ({"warmed": True}, {"warmed": False}))

    def test_bootstrap_for_a_new_browser_is_empty(self):
        body = self.client.get("/api/chat-bootstrap", params={"client_id": str(uuid4())}).json()
        self.assertEqual(body, {"chats": [], "latest": {}})
