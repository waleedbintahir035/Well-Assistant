import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pyotp
from fastapi.testclient import TestClient

import accounts
from server import app

PASSWORD = "correct horse battery"


def _code(secret):
    return pyotp.TOTP(secret).now()


class AccountTests(unittest.TestCase):
    def setUp(self):
        # Never touch the real accounts file: it holds your actual admin.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path_patch = mock.patch.object(accounts, "_path", lambda: Path(folder.name) / "accounts.json")
        path_patch.start()
        self.addCleanup(path_patch.stop)
        accounts._sessions.clear()
        accounts._failures.clear()
        patch = mock.patch.dict(os.environ, {"WELL_AUTH": "on"})
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("ADMIN_EMAIL", "SMTP_HOST", "TOTP_WINDOW", "APP_URL"):  # your real .env must not leak into tests
            os.environ.pop(name, None)
        self.client = TestClient(app, base_url="http://testserver")

    def enrol(self, client, email, token):
        info = client.get(f"/api/auth/invite/{token}").json()
        self.assertTrue(info["qr"].startswith("data:image/png;base64,"))
        return info["secret"], client.post("/api/auth/accept", json={"token": token, "password": PASSWORD,
                                                                      "code": _code(info["secret"])})

    def make_admin(self):
        token = self.client.post("/api/auth/setup", json={"email": "Admin@Example.com"}).json()["token"]
        secret, response = self.enrol(self.client, "admin@example.com", token)
        self.assertEqual(response.status_code, 200)
        return secret

    def test_api_needs_sign_in_and_setup_is_offered_first(self):
        self.assertTrue(self.client.get("/api/auth/status").json()["setup_needed"])
        self.assertEqual(self.client.get("/api/documents").status_code, 401)
        self.assertEqual(self.client.get("/health").status_code, 401)

    def test_first_admin_enrols_and_is_signed_in(self):
        self.make_admin()
        self.assertEqual(self.client.get("/api/documents").status_code, 200)
        status = self.client.get("/api/auth/status").json()
        self.assertEqual(status["user"], {"email": "admin@example.com", "role": "admin"})
        self.assertFalse(status["setup_needed"])
        self.assertEqual(self.client.post("/api/auth/setup", json={"email": "x@y.com"}).status_code, 400)

    def test_admin_email_setting_locks_first_admin(self):
        with mock.patch.dict(os.environ, {"ADMIN_EMAIL": "owner@example.com"}):
            self.assertEqual(self.client.post("/api/auth/setup", json={"email": "intruder@example.com"}).status_code, 400)
            self.assertEqual(self.client.post("/api/auth/setup", json={"email": "Owner@Example.com"}).status_code, 200)

    def test_wrong_code_does_not_finish_enrolment(self):
        token = self.client.post("/api/auth/setup", json={"email": "a@b.com"}).json()["token"]
        bad = self.client.post("/api/auth/accept", json={"token": token, "password": PASSWORD, "code": "000000"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.get("/api/documents").status_code, 401)

    def test_short_password_rejected(self):
        token = self.client.post("/api/auth/setup", json={"email": "a@b.com"}).json()["token"]
        secret = self.client.get(f"/api/auth/invite/{token}").json()["secret"]
        bad = self.client.post("/api/auth/accept", json={"token": token, "password": "short", "code": _code(secret)})
        self.assertEqual(bad.status_code, 400)

    def test_login_needs_password_and_code_and_a_code_works_once(self):
        secret = self.make_admin()
        fresh = TestClient(app)
        login = lambda **kw: fresh.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD,
                                                                    "code": _code(secret), **kw})
        self.assertEqual(login(password="wrong-password").status_code, 401)
        self.assertEqual(login(code="123456").status_code, 401)
        # the code used while enrolling cannot be replayed, so move to the next time step
        with mock.patch("accounts.time.time", return_value=__import__("time").time() + 30):
            code = pyotp.TOTP(secret).at(__import__("time").time() + 30)
            ok = fresh.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD, "code": code})
            self.assertEqual(ok.status_code, 200)
            replay = TestClient(app).post("/api/auth/login", json={"email": "admin@example.com",
                                                                  "password": PASSWORD, "code": code})
            self.assertEqual(replay.status_code, 401)
        self.assertEqual(fresh.get("/api/documents").status_code, 200)

    def test_two_step_sign_in_password_then_code(self):
        secret = self.make_admin()
        fresh = TestClient(app)
        creds = {"email": "admin@example.com", "password": PASSWORD}
        self.assertEqual(fresh.post("/api/auth/password", json={**creds, "password": "wrong-password"}).status_code, 401)
        token = fresh.post("/api/auth/password", json=creds).json()["token"]
        self.assertEqual(fresh.get("/api/documents").status_code, 401)  # password alone is not a session
        later = __import__("time").time() + 30  # the enrolment code cannot be replayed
        with mock.patch("accounts.time.time", return_value=later):
            self.assertEqual(fresh.post("/api/auth/code", json={"token": token, "code": "000000"}).status_code, 401)
            ok = fresh.post("/api/auth/code", json={"token": token, "code": pyotp.TOTP(secret).at(later)})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(fresh.get("/api/documents").status_code, 200)
        self.assertEqual(TestClient(app).post("/api/auth/code", json={"token": "nope", "code": "123456"}).status_code, 401)

    def test_repeated_failures_lock_the_account(self):
        secret = self.make_admin()
        other = TestClient(app)
        for _ in range(accounts.MAX_FAILURES):
            other.post("/api/auth/login", json={"email": "admin@example.com", "password": "nope", "code": "111111"})
        locked = other.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD,
                                                      "code": _code(secret)})
        self.assertEqual(locked.status_code, 401)
        self.assertIn("Too many", locked.json()["detail"])

    def test_admin_invites_user_who_cannot_use_admin_panel(self):
        self.make_admin()
        added = self.client.post("/api/admin/users", json={"email": "Sam@Example.com", "role": "user"}).json()
        self.assertFalse(added["emailed"])  # no SMTP in tests
        self.assertIn("/?invite=", added["link"])
        token = added["link"].split("invite=")[1]
        member = TestClient(app)
        secret, response = self.enrol(member, "sam@example.com", token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(member.get("/api/documents").status_code, 200)
        self.assertEqual(member.get("/api/admin/users").status_code, 403)
        self.assertEqual(member.post("/api/admin/users", json={"email": "x@y.com"}).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/users").json()["users"][1]["status"], "active")
        # the invite link is single use
        self.assertEqual(TestClient(app).get(f"/api/auth/invite/{token}").status_code, 400)

    def test_disabled_user_loses_access_and_last_admin_is_protected(self):
        self.make_admin()
        token = self.client.post("/api/admin/users", json={"email": "sam@example.com"}).json()["link"].split("invite=")[1]
        member = TestClient(app)
        self.enrol(member, "sam@example.com", token)
        self.assertEqual(self.client.post("/api/admin/users/sam@example.com/disable", json={"disabled": True}).status_code, 200)
        self.assertEqual(member.get("/api/documents").status_code, 401)
        self.assertEqual(self.client.post("/api/admin/users/admin@example.com/disable", json={"disabled": True}).status_code, 400)
        self.assertEqual(self.client.delete("/api/admin/users/admin@example.com").status_code, 400)
        self.assertEqual(self.client.delete("/api/admin/users/sam@example.com").status_code, 200)

    def test_cross_site_write_is_blocked(self):
        self.make_admin()
        blocked = self.client.post("/api/auth/logout", headers={"Origin": "http://evil.example"})
        self.assertEqual(blocked.status_code, 403)

    def test_logout_ends_session(self):
        self.make_admin()
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/documents").status_code, 401)

    def test_expired_invite_is_refused(self):
        token = accounts.start_setup("a@b.com")
        users = accounts._load()
        users["a@b.com"]["invite_expires"] = 1
        accounts._save(users)
        with self.assertRaises(accounts.AuthError):
            accounts.invite_info(token)

    def test_passwords_are_hashed(self):
        self.make_admin()
        self.assertNotIn(PASSWORD, accounts._path().read_text(encoding="utf-8"))

    def test_invite_email_has_qr_and_link(self):
        sent = []

        class FakeSMTP:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def starttls(self): pass
            def login(self, *a): pass
            def send_message(self, message): sent.append(message)

        env = {"SMTP_HOST": "mail.example.com", "SMTP_FROM": "app@example.com"}
        with mock.patch.dict(os.environ, env), mock.patch("accounts.smtplib.SMTP", FakeSMTP):
            ok, _ = accounts.send_invite_email("sam@example.com", "http://x/?invite=t", pyotp.random_base32())
        self.assertTrue(ok)
        self.assertEqual(sent[0]["To"], "sam@example.com")
        kinds = [part.get_content_type() for part in sent[0].walk()]
        self.assertIn("image/png", kinds)
        self.assertIn("http://x/?invite=t", sent[0].get_body(("plain",)).get_content())


class SessionRestartTests(unittest.TestCase):
    def test_session_survives_a_restart_but_not_logout(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(accounts, "_path", lambda: Path(folder.name) / "accounts.json"):
            users = {"a@b.co": {"email": "a@b.co", "role": "admin", "confirmed": True}}
            with mock.patch.object(accounts, "_load", lambda: users):
                accounts._sessions.clear()
                token = accounts._new_session("a@b.co")
                self.assertNotIn(token, (Path(folder.name) / "sessions.json").read_text())  # hashes only
                accounts._sessions.clear()                      # the server restarts
                accounts._sessions_loaded_from = None
                self.assertEqual(accounts.user_for_session(token)["email"], "a@b.co")
                accounts.logout(token)
                accounts._sessions.clear()
                accounts._sessions_loaded_from = None
                self.assertIsNone(accounts.user_for_session(token))


if __name__ == "__main__":
    unittest.main()


class ChatOwnershipTests(AccountTests):
    def test_chats_follow_the_person_across_browsers_and_stay_private(self):
        import uuid
        import chat_store
        self.make_admin()
        chat = str(uuid.uuid4())
        # the chat store is the real database: remove what this test saves, even if it fails
        self.addCleanup(chat_store.delete_chat, chat, "user:admin@example.com")
        self.addCleanup(chat_store.delete_chat, chat, "user:sam@example.com")
        body = {"client_id": str(uuid.uuid4()), "document": "r.pdf", "messages": [{"role": "user", "content": "hello"}]}
        self.assertEqual(self.client.put(f"/api/chats/{chat}", json=body).status_code, 200)
        # a different browser (different client id) signing in as the same person sees it
        token = self.client.post("/api/admin/users", json={"email": "sam@example.com"}).json()["link"].split("invite=")[1]
        other_browser = TestClient(app)
        self.enrol(other_browser, "sam@example.com", token)
        mine = self.client.get("/api/chats", params={"client_id": str(uuid.uuid4()), "document": "r.pdf"}).json()["chats"]
        self.assertEqual([c["id"] for c in mine], [chat])
        self.assertEqual(self.client.get(f"/api/chats/{chat}", params={"client_id": str(uuid.uuid4())}).json()["messages"][0]["content"], "hello")
        # another person cannot see it, even by sending the same client id
        theirs = other_browser.get("/api/chats", params={"client_id": body["client_id"], "document": "r.pdf"}).json()["chats"]
        self.assertEqual(theirs, [])
        self.assertEqual(other_browser.get(f"/api/chats/{chat}", params={"client_id": body["client_id"]}).status_code, 404)

    def test_ordinary_users_cannot_change_shared_things(self):
        from io import BytesIO
        self.make_admin()
        token = self.client.post("/api/admin/users", json={"email": "sam@example.com"}).json()["link"].split("invite=")[1]
        user = TestClient(app, base_url="http://testserver")
        self.enrol(user, "sam@example.com", token)
        files = {"file": ("x.pdf", BytesIO(b"%PDF-1.4"), "application/pdf")}
        refused = [
            user.post("/api/documents", files=files),
            user.post("/api/documents/jobs", files={"file": ("x.pdf", BytesIO(b"%PDF-1.4"), "application/pdf")}),
            user.delete("/api/documents/anything.pdf"),
            user.get("/api/integrations"),
            user.post("/api/integrations/slack/switch", json={"on": True}),
            user.get("/api/alerts/pending"),
            user.post("/api/alerts/approval", json={"on": True}),
            user.post("/api/alerts/pending/nope/send"),
            user.get("/api/alert-rules"),
            user.get("/api/admin/users"),
            user.post("/api/admin/users", json={"email": "z@example.com"}),
        ]
        self.assertEqual([r.status_code for r in refused], [403] * len(refused))
        # they can still read and chat
        self.assertEqual(user.get("/api/documents").status_code, 200)
        # and the admin still can
        self.assertEqual(self.client.get("/api/integrations").status_code, 200)
        self.assertEqual(self.client.get("/api/alerts/pending").status_code, 200)
