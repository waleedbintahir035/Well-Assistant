import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import webguard


def fresh_client():
    import server
    webguard.limiter.reset()
    return TestClient(server.app)


def limits_on():
    return mock.patch.dict(os.environ, {"RATE_LIMIT": "on"})


class HeaderTests(unittest.TestCase):
    def test_security_headers_on_pages_and_api(self):
        client = fresh_client()
        for path in ("/", "/api/health"):
            reply = client.get(path)
            for name in ("content-security-policy", "x-content-type-options", "x-frame-options",
                         "referrer-policy", "permissions-policy"):
                self.assertIn(name, reply.headers, f"{name} missing on {path}")
            self.assertEqual(reply.headers["x-content-type-options"], "nosniff")
            self.assertNotIn("strict-transport-security", reply.headers)

    def test_csp_blocks_other_sites_and_allows_only_the_themes_inline_script_by_hash(self):
        policy = webguard.content_security_policy()
        self.assertIn("default-src 'self'", policy)
        self.assertIn("object-src 'none'", policy)
        self.assertIn("frame-ancestors 'self'", policy)
        scripts = next(p for p in policy.split("; ") if p.startswith("script-src"))
        self.assertNotIn("unsafe-inline", scripts)
        self.assertIn("'sha256-", scripts)

    def test_hsts_only_over_https(self):
        self.assertNotIn("strict-transport-security", webguard.security_headers(False))
        self.assertIn("strict-transport-security", webguard.security_headers(True))


class LimiterTests(unittest.TestCase):
    def test_blocks_after_the_limit_and_reports_the_wait(self):
        limiter = webguard.Limiter()
        results = [limiter.hit("r", "a", 3, 60, now=float(i)) for i in range(5)]
        self.assertEqual(results[:3], [0, 0, 0])
        self.assertGreater(results[3], 0)
        self.assertLessEqual(results[3], 60)

    def test_window_slides_and_callers_are_separate(self):
        limiter = webguard.Limiter()
        for i in range(3):
            limiter.hit("r", "a", 3, 60, now=float(i))
        self.assertGreater(limiter.hit("r", "a", 3, 60, now=10.0), 0)
        self.assertEqual(limiter.hit("r", "b", 3, 60, now=10.0), 0)
        self.assertEqual(limiter.hit("r", "a", 3, 60, now=70.0), 0)


class EndpointLimitTests(unittest.TestCase):
    def test_login_is_limited_per_address(self):
        client = fresh_client()
        with limits_on():
            return self._login_checks(client)

    def _login_checks(self, client):
        codes = [client.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 12, "code": "000000"}).status_code
                 for _ in range(12)]
        self.assertEqual(codes[-1], 429)
        self.assertNotIn(429, codes[:10])
        blocked = client.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 12, "code": "000000"})
        self.assertIn("retry-after", blocked.headers)
        self.assertIn("content-security-policy", blocked.headers)

    def test_chat_is_limited_per_minute(self):
        import server
        client = fresh_client()
        body = {"chat_id": "00000000-0000-0000-0000-000000000009", "messages": [{"role": "user", "content": "hello"}]}
        with limits_on(), mock.patch("server.accounts.enabled", return_value=False), \
                mock.patch("server.chat_response", return_value=(200, {"message": "hi"})):
            codes = [client.post("/api/chat", json=body).status_code for _ in range(22)]
        self.assertEqual(codes[:20], [200] * 20)
        self.assertEqual(codes[20:], [429, 429])

    def test_rate_limit_off_switch(self):
        client = fresh_client()
        with mock.patch.dict(os.environ, {"RATE_LIMIT": "off"}):
            codes = [client.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 12, "code": "000000"}).status_code
                     for _ in range(14)]
        self.assertNotIn(429, codes)

    def test_forwarded_address_is_ignored_unless_proxy_is_trusted(self):
        scope = {"client": ("10.0.0.5", 1), "headers": [(b"x-forwarded-for", b"203.0.113.9")]}
        self.assertEqual(webguard.client_address(scope), "10.0.0.5")
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "on"}):
            self.assertEqual(webguard.client_address(scope), "203.0.113.9")


if __name__ == "__main__":
    unittest.main()
