"""Browser security headers and request rate limits, as one pure-ASGI middleware.

Headers: a content-security policy (scripts only from this site plus the page's own inline theme snippet,
matched by hash), no framing by other sites, no content sniffing, a strict referrer policy, and HSTS when
the request came in over HTTPS.

Rate limits stop password guessing and model-cost abuse. They are in memory and per process (a single
server, which is how this app runs; behind several workers each would count separately). Limits are
sliding windows. The caller is the signed-in user for chat and upload paths, otherwise the client address.
Behind a reverse proxy or tunnel set TRUST_PROXY=on so the real address is read from X-Forwarded-For;
leave it off when the server is reached directly, because the header can then be forged.

Settings: RATE_LIMIT=off turns limits off (tests, local debugging). Headers are always on.
"""

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import deque
from http.cookies import SimpleCookie
from pathlib import Path

import accounts
import auth_routes

log = logging.getLogger("llama_chat.webguard")

WEB_ROOT = Path(__file__).parent / "web"

# (name, who is counted, max requests, window seconds, matcher)
AUTH_PATHS = ("/api/auth/setup", "/api/auth/accept", "/api/auth/login", "/api/auth/password", "/api/auth/code")
CHAT_PATHS = ("/api/chat", "/api/chat/stream", "/api/chat/langchain", "/api/replay/ask")
UPLOAD_PATHS = ("/api/documents", "/api/documents/jobs", "/api/logs", "/api/export/xlsx")

RULES = (
    ("login", "ip", 10, 60, lambda m, p: m == "POST" and p in AUTH_PATHS),
    ("chat-minute", "user", 20, 60, lambda m, p: m == "POST" and p in CHAT_PATHS),
    ("chat-hour", "user", 300, 3600, lambda m, p: m == "POST" and p in CHAT_PATHS),
    ("upload", "user", 20, 3600, lambda m, p: m == "POST" and p in UPLOAD_PATHS),
    ("api", "ip", 600, 60, lambda m, p: p.startswith("/api/")),
)

_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)


def _inline_script_hashes():
    """CSP hashes for the page's own inline scripts, so no blanket 'unsafe-inline' is needed for scripts."""
    try:
        page = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
    except OSError:
        return []
    hashes = []
    for body in _INLINE_SCRIPT.findall(page):
        if body.strip():
            digest = hashlib.sha256(body.encode("utf-8")).digest()
            hashes.append("'sha256-" + base64.b64encode(digest).decode() + "'")
    return hashes


def content_security_policy():
    scripts = " ".join(["'self'"] + _inline_script_hashes())
    return "; ".join([
        "default-src 'self'",
        f"script-src {scripts}",
        "style-src 'self' 'unsafe-inline'",   # the app sets some styles from script
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "frame-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    ])


def security_headers(https):
    headers = {
        "content-security-policy": content_security_policy(),
        "x-content-type-options": "nosniff",
        "x-frame-options": "SAMEORIGIN",
        "referrer-policy": "strict-origin-when-cross-origin",
        "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "cross-origin-opener-policy": "same-origin",
    }
    if https:
        headers["strict-transport-security"] = "max-age=31536000; includeSubDomains"
    return headers


class Limiter:
    """Sliding-window counters keyed by (rule, caller)."""

    def __init__(self):
        self._hits = {}
        self._lock = threading.Lock()
        self._sweep_at = 0.0

    def hit(self, rule, caller, limit, window, now=None):
        """Count a request. Returns 0 if allowed, else the seconds to wait."""
        now = time.monotonic() if now is None else now
        with self._lock:
            queue = self._hits.setdefault((rule, caller), deque())
            while queue and queue[0] <= now - window:
                queue.popleft()
            if len(queue) >= limit:
                return max(1, int(queue[0] + window - now) + 1)
            queue.append(now)
            if now - self._sweep_at > 300:
                self._sweep_at = now
                for key in [k for k, q in self._hits.items() if not q or q[-1] <= now - 3700]:
                    self._hits.pop(key, None)
            return 0

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = Limiter()


def rate_limiting_on():
    return os.environ.get("RATE_LIMIT", "on").strip().lower() not in ("off", "0", "false", "no")


def _header(scope, name):
    wanted = name.lower().encode()
    for key, value in scope.get("headers", []):
        if key == wanted:
            return value.decode("latin-1")
    return ""


def client_address(scope):
    if os.environ.get("TRUST_PROXY", "off").strip().lower() in ("on", "1", "true", "yes"):
        forwarded = _header(scope, "x-forwarded-for").split(",")[0].strip()
        if forwarded:
            return forwarded
    client = scope.get("client")
    return client[0] if client else "unknown"


def _is_https(scope):
    if scope.get("scheme") == "https":
        return True
    trusted = os.environ.get("TRUST_PROXY", "off").strip().lower() in ("on", "1", "true", "yes")
    return trusted and _header(scope, "x-forwarded-proto").split(",")[0].strip() == "https"


def _signed_in_user(scope):
    if not accounts.enabled():
        return None
    jar = SimpleCookie()
    try:
        jar.load(_header(scope, "cookie"))
    except Exception:
        return None
    morsel = jar.get(auth_routes.COOKIE)
    user = accounts.user_for_session(morsel.value) if morsel else None
    return user["email"] if user else None


def check(scope):
    """None if the request may go ahead, else (rule name, seconds to wait)."""
    method, path = scope.get("method", ""), scope.get("path", "")
    address = client_address(scope)
    who = None
    for name, counted, limit, window, matches in RULES:
        if not matches(method, path):
            continue
        if counted == "user":
            if who is None:
                email = _signed_in_user(scope)
                who = f"user:{email}" if email else f"ip:{address}"
            caller = who
        else:
            caller = "ip:" + address
        wait = limiter.hit(name, caller, limit, window)
        if wait:
            return name, wait, caller
    return None


class WebGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if rate_limiting_on():
            blocked = check(scope)
            if blocked:
                rule, wait, caller = blocked
                log.warning("Rate limit hit: %s by %s on %s %s", rule, caller, scope.get("method"), scope.get("path"))
                body = json.dumps({"detail": "Too many requests. Please wait a moment and try again."}).encode()
                headers = security_headers(_is_https(scope))
                headers.update({"content-type": "application/json", "retry-after": str(wait),
                                "content-length": str(len(body))})
                await send({"type": "http.response.start", "status": 429,
                            "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})
                await send({"type": "http.response.body", "body": body})
                return
        extra = security_headers(_is_https(scope))

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                present = {key.lower() for key, _ in message.get("headers", [])}
                added = [(k.encode(), v.encode()) for k, v in extra.items() if k.encode() not in present]
                message = {**message, "headers": list(message.get("headers", [])) + added}
            await send(message)

        await self.app(scope, receive, send_with_headers)
