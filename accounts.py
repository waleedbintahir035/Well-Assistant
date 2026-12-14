"""Web-app accounts: email + password + 6-digit authenticator code, with an admin who invites users.

How it works
  * An admin adds an email. The app makes a one-time invite link and a TOTP secret for that person and
    emails them a QR code (or the admin copies the link if no mail server is configured).
  * The person opens the link, scans the QR code in an authenticator app (Google/Microsoft Authenticator,
    Authy, 1Password...), chooses a password and types the first 6-digit code. Then they can sign in with
    email + password + current code.
  * The first admin is created from the sign-in screen while no account exists yet.

Passwords are stored as scrypt hashes, invite links as SHA-256 hashes. Sessions are kept in memory and saved to
sessions.json (hashed tokens only), so a restart does not sign people out until the 12 hours end. Set WELL_AUTH=off to turn the whole thing off (single-user local use).
Nothing here needs a network service except the optional SMTP server for invite emails.
"""

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import smtplib
import threading
import time
from email.message import EmailMessage

import pyotp
import qrcode

from rag import settings

ISSUER = "LMKR Well Assistant"
MIN_PASSWORD = 10
INVITE_HOURS = 72
SESSION_HOURS = 12
MAX_FAILURES = 5
LOCK_SECONDS = 300
ROLES = ("admin", "user")

_lock = threading.RLock()
_sessions = {}   # sha256(token) -> {"email", "expires"}; also kept in sessions.json so a restart does not sign people out
_sessions_loaded_from = None
_failures = {}   # attempted email -> [count, locked_until]


class AuthError(ValueError):
    """A problem the person can fix (shown to them as is)."""


def enabled():
    return os.environ.get("WELL_AUTH", "on").strip().lower() not in ("off", "0", "false", "no")


def _path():
    return settings.EXTRACTED_DATA_DIR / "accounts.json"


def _load():
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(users):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(users, indent=2), encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)


def _sessions_path():
    return _path().with_name("sessions.json")  # beside accounts.json


def _restore_sessions():
    """Load saved sessions once per data folder (only hashes of tokens are stored, never the tokens)."""
    global _sessions_loaded_from
    path = _sessions_path()
    if _sessions_loaded_from == path:
        return
    _sessions_loaded_from = path
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    now = time.time()
    if isinstance(saved, dict):
        for key, item in saved.items():
            if isinstance(item, dict) and item.get("expires", 0) > now and item.get("email"):
                _sessions.setdefault(key, {"email": item["email"], "expires": item["expires"]})


def _persist_sessions():
    now = time.time()
    for key in [k for k, v in _sessions.items() if v["expires"] < now]:
        _sessions.pop(key, None)
    path = _sessions_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(_sessions), encoding="utf-8")
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, path)
    except OSError:
        pass  # sessions then last until the next restart, as before


def _norm(email):
    email = (email or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
        raise AuthError("Enter a valid email address.")
    return email


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        salt_hex, digest_hex = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, AttributeError):
        return False


_DUMMY = hash_password("not-a-real-password")  # so unknown emails cost the same time as known ones


def _check_code(user, code):
    """True if `code` is the current (or adjacent) 6-digit code and was not already used."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return False
    totp = pyotp.TOTP(user["secret"])
    now_step = int(time.time() // 30)
    # TOTP_WINDOW=2 also accepts codes up to ~75 s off, for a server clock that cannot be synced (default 1)
    window = min(max(int(os.environ.get("TOTP_WINDOW", "1") or 1), 1), 4)
    for step in sorted(range(now_step - window, now_step + window + 1), key=lambda step: abs(step - now_step)):
        if hmac.compare_digest(totp.generate_otp(step), code) and step > user.get("last_step", 0):
            user["last_step"] = step  # a code works once
            return True
    return False


def qr_data_uri(uri):
    return "data:image/png;base64," + base64.b64encode(_qr_png(uri)).decode()


def _qr_png(uri):
    buffer = io.BytesIO()
    qrcode.make(uri, box_size=6, border=2).save(buffer, format="PNG")
    return buffer.getvalue()


def _new_invite(user):
    """Give `user` a fresh one-time link and TOTP secret (any earlier link stops working)."""
    token = secrets.token_urlsafe(32)
    user.update(secret=pyotp.random_base32(), invite=_hash(token), invite_expires=time.time() + INVITE_HOURS * 3600,
                confirmed=False, password=None, last_step=0)
    return token


def needs_setup():
    """True until a first admin has finished enrolling (an unfinished one can be restarted)."""
    return not any(user.get("confirmed") for user in _load().values())


def start_setup(email):
    """Create the first admin (only while no account exists). Returns the invite token."""
    with _lock:
        users = _load()
        if any(user.get("confirmed") for user in users.values()):
            raise AuthError("Setup is already done. Sign in instead.")
        users = {}  # drop any half-finished setup
        email = _norm(email)
        owner = os.environ.get("ADMIN_EMAIL", "").strip().lower()
        if owner and email != owner:  # on a public host only the owner may claim the first admin account
            raise AuthError("Only the configured admin email can set this app up.")
        user = {"email": email, "role": "admin", "disabled": False, "created": time.time()}
        token = _new_invite(user)
        users[email] = user
        _save(users)
        return token


def invite(email, role="user"):
    """Admin adds (or re-invites) a person. Returns (email, token, totp_secret)."""
    if role not in ROLES:
        raise AuthError("Unknown role.")
    with _lock:
        users = _load()
        email = _norm(email)
        user = users.get(email) or {"email": email, "role": role, "disabled": False, "created": time.time()}
        user["role"] = role
        token = _new_invite(user)
        users[email] = user
        _save(users)
        _drop_sessions(email)
        return email, token, user["secret"]


def _find_by_token(users, token):
    hashed = _hash(token or "")
    for user in users.values():
        if user.get("invite") and hmac.compare_digest(user["invite"], hashed):
            if user.get("invite_expires", 0) < time.time():
                raise AuthError("This invite link has expired. Ask your admin for a new one.")
            return user
    raise AuthError("This invite link is not valid.")


def invite_info(token):
    with _lock:
        user = _find_by_token(_load(), token)
        uri = pyotp.TOTP(user["secret"]).provisioning_uri(name=user["email"], issuer_name=ISSUER)
        return {"email": user["email"], "secret": user["secret"], "qr": qr_data_uri(uri)}


def accept_invite(token, password, code):
    """Finish enrolment: set the password and prove the authenticator works. Returns a session token."""
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"Use a password of at least {MIN_PASSWORD} characters.")
    with _lock:
        users = _load()
        user = _find_by_token(users, token)
        if not _check_code(user, code):
            _save(users)
            raise AuthError("That code is not right. Wait for the next code and try again. If it keeps failing, the clock on the server computer may be wrong.")
        user.update(password=hash_password(password), confirmed=True, invite=None, invite_expires=0)
        _save(users)
        return _new_session(user["email"])


def _new_session(email):
    token = secrets.token_urlsafe(32)
    with _lock:
        _restore_sessions()
        _sessions[_hash(token)] = {"email": email, "expires": time.time() + SESSION_HOURS * 3600}
        _persist_sessions()
    return token


def _drop_sessions(email):
    _restore_sessions()
    for key in [k for k, v in _sessions.items() if v["email"] == email]:
        _sessions.pop(key, None)
    _persist_sessions()


def login(email, password, code):
    """Check email + password + code together; one vague error for every kind of failure."""
    key = (email or "").strip().lower()[:254]
    with _lock:
        failures = _failures.get(key, [0, 0])
        if failures[1] > time.time():
            raise AuthError("Too many tries. Wait a few minutes and try again.")
        users = _load()
        user = users.get(key)
        password_ok = verify_password(password or "", (user or {}).get("password") or _DUMMY)
        ok = bool(user) and password_ok and user.get("confirmed") and not user.get("disabled") and _check_code(user, code)
        if not ok:
            failures[0] += 1
            if failures[0] >= MAX_FAILURES:
                failures[:] = [0, time.time() + LOCK_SECONDS]
            _failures[key] = failures
            raise AuthError("Email, password or code is wrong.")
        _failures.pop(key, None)
        _save(users)  # remembers the used code
        return _new_session(key)


_pending = {}  # sha256(step-1 token) -> {"email", "expires", "tries"}
PENDING_SECONDS = 300


def _fail(key):
    failures = _failures.get(key, [0, 0])
    failures[0] += 1
    if failures[0] >= MAX_FAILURES:
        failures[:] = [0, time.time() + LOCK_SECONDS]
    _failures[key] = failures


def check_password(email, password):
    """Step 1 of sign-in: email + password. Returns a short-lived token for the code screen."""
    key = (email or "").strip().lower()[:254]
    with _lock:
        if _failures.get(key, [0, 0])[1] > time.time():
            raise AuthError("Too many tries. Wait a few minutes and try again.")
        user = _load().get(key)
        password_ok = verify_password(password or "", (user or {}).get("password") or _DUMMY)
        if not (user and password_ok and user.get("confirmed") and not user.get("disabled")):
            _fail(key)
            raise AuthError("Email or password is wrong.")
        token = secrets.token_urlsafe(32)
        _pending[_hash(token)] = {"email": key, "expires": time.time() + PENDING_SECONDS, "tries": 0}
        return token


def check_code(pending_token, code):
    """Step 2 of sign-in: the 6-digit code. Returns a session token."""
    with _lock:
        entry = _pending.get(_hash(pending_token or ""))
        if not entry or entry["expires"] < time.time():
            _pending.pop(_hash(pending_token or ""), None)
            raise AuthError("That sign-in step timed out. Start again.")
        users = _load()
        user = users.get(entry["email"])
        if _failures.get(entry["email"], [0, 0])[1] > time.time():
            raise AuthError("Too many tries. Wait a few minutes and try again.")
        if not user or user.get("disabled") or not _check_code(user, code):
            entry["tries"] += 1
            _fail(entry["email"])
            if entry["tries"] >= MAX_FAILURES:
                _pending.pop(_hash(pending_token), None)
            raise AuthError("That code is not right. Wait for the next code and try again.")
        _pending.pop(_hash(pending_token), None)
        _failures.pop(entry["email"], None)
        _save(users)  # remembers the used code
        return _new_session(entry["email"])


def logout(token):
    with _lock:
        _restore_sessions()
        _sessions.pop(_hash(token or ""), None)
        _persist_sessions()


def user_for_session(token):
    """{"email", "role"} for a live session, else None."""
    if not token:
        return None
    with _lock:
        _restore_sessions()
        session = _sessions.get(_hash(token))
        if not session or session["expires"] < time.time():
            if session:
                _sessions.pop(_hash(token), None)
                _persist_sessions()
            return None
        user = _load().get(session["email"])
        if not user or user.get("disabled"):
            return None
        return {"email": user["email"], "role": user["role"]}


def list_users():
    with _lock:
        rows = []
        for user in _load().values():
            status = "disabled" if user.get("disabled") else "active" if user.get("confirmed") else "invited"
            rows.append({"email": user["email"], "role": user["role"], "status": status})
        return sorted(rows, key=lambda row: row["email"])


def _admins_left(users, excluding):
    return [u for u in users.values()
            if u["role"] == "admin" and u["email"] != excluding and not u.get("disabled") and u.get("confirmed")]


def set_disabled(email, disabled):
    with _lock:
        users = _load()
        user = users.get(_norm(email))
        if not user:
            raise AuthError("No such user.")
        if disabled and user["role"] == "admin" and not _admins_left(users, user["email"]):
            raise AuthError("You cannot disable the last admin.")
        user["disabled"] = bool(disabled)
        _save(users)
        _drop_sessions(user["email"])


def remove(email):
    with _lock:
        users = _load()
        email = _norm(email)
        if email not in users:
            raise AuthError("No such user.")
        if users[email]["role"] == "admin" and not _admins_left(users, email):
            raise AuthError("You cannot remove the last admin.")
        del users[email]
        _save(users)
        _drop_sessions(email)


# ---- invite email ----------------------------------------------------------------------------------------

def mail_configured():
    return bool(os.environ.get("SMTP_HOST", "").strip())


def send_invite_email(email, link, secret):
    """Email the QR code and the setup link. Returns (sent, message)."""
    if not mail_configured():
        return False, "No mail server is set up (SMTP_HOST), so copy the link and send it yourself."
    uri = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)
    sender = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or "no-reply@localhost"
    message = EmailMessage()
    message["Subject"] = f"Your {ISSUER} account"
    message["From"], message["To"] = sender, email
    message.set_content(
        f"You have been invited to {ISSUER}.\n\n1. Open this link: {link}\n"
        "2. Scan the QR code in an authenticator app, choose a password and enter the 6-digit code.\n"
        f"The link works once and expires in {INVITE_HOURS} hours.\n")
    message.add_alternative(
        f"<p>You have been invited to <b>{ISSUER}</b>.</p>"
        f"<p>1. Open <a href=\"{link}\">this setup link</a>.<br>"
        "2. Scan this QR code in an authenticator app, choose a password and enter the 6-digit code.</p>"
        "<p><img src=\"cid:qr\" alt=\"QR code\" width=\"220\" height=\"220\"></p>"
        f"<p>The link works once and expires in {INVITE_HOURS} hours.</p>", subtype="html")
    message.get_payload()[1].add_related(_qr_png(uri), "image", "png", cid="<qr>")
    try:
        port = int(os.environ.get("SMTP_PORT") or 587)
        if os.environ.get("SMTP_SECURITY", "starttls").lower() == "ssl":
            server = smtplib.SMTP_SSL(os.environ["SMTP_HOST"], port, timeout=15)
        else:
            server = smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=15)
        with server:
            if os.environ.get("SMTP_SECURITY", "starttls").lower() == "starttls":
                server.starttls()
            if os.environ.get("SMTP_USER"):
                server.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        return False, f"The email could not be sent ({type(error).__name__}). Copy the link and send it yourself."
    return True, f"Emailed to {email}."
