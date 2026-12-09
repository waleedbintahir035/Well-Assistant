"""Sign-in, invite and admin endpoints, plus the middleware that keeps the API behind a session."""

import os
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import accounts

COOKIE = "well_session"
router = APIRouter()

# Everything under these prefixes needs a signed-in user. The sign-in page itself (/, js, css) stays open.
PROTECTED = ("/api/", "/health", "/reports/")
OPEN = ("/api/auth/",)


async def guard(request: Request, call_next):
    """Block unauthenticated API calls and cross-site writes."""
    path = request.url.path
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)
    if accounts.enabled() and path.startswith(PROTECTED) and not path.startswith(OPEN):
        if not accounts.user_for_session(request.cookies.get(COOKIE)):
            return JSONResponse({"detail": "Sign in required."}, status_code=401)
    return await call_next(request)


def _user(request: Request):
    return accounts.user_for_session(request.cookies.get(COOKIE))


def _admin(request: Request):
    user = _user(request)
    if accounts.enabled() and not (user and user["role"] == "admin"):
        raise HTTPException(status_code=403, detail="Admins only.")
    return user


def _fail(error):
    raise HTTPException(status_code=400, detail=str(error))


def _start_session(request: Request, response: Response, token):
    response.set_cookie(COOKIE, token, max_age=accounts.SESSION_HOURS * 3600, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")


class EmailRequest(BaseModel):
    email: str = Field(max_length=254)


class LoginRequest(EmailRequest):
    password: str = Field(max_length=200)
    code: str = Field(max_length=12)


class PasswordRequest(EmailRequest):
    password: str = Field(max_length=200)


class CodeRequest(BaseModel):
    token: str = Field(max_length=200)
    code: str = Field(max_length=12)


class AcceptRequest(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=200)
    code: str = Field(max_length=12)


class InviteRequest(EmailRequest):
    role: str = "user"


class DisableRequest(BaseModel):
    disabled: bool


@router.get("/api/auth/status")
def status(request: Request):
    return {"enabled": accounts.enabled(), "setup_needed": accounts.enabled() and accounts.needs_setup(),
            "user": _user(request) if accounts.enabled() else None}


@router.post("/api/auth/setup")
def setup(body: EmailRequest, request: Request):
    """First run only: name the first admin. Returns the one-time token for the enrolment screen."""
    try:
        return {"token": accounts.start_setup(body.email)}
    except accounts.AuthError as error:
        _fail(error)


@router.get("/api/auth/invite/{token}")
def invite_info(token: str):
    try:
        return accounts.invite_info(token)
    except accounts.AuthError as error:
        _fail(error)


@router.post("/api/auth/accept")
def accept(body: AcceptRequest, request: Request, response: Response):
    try:
        _start_session(request, response, accounts.accept_invite(body.token, body.password, body.code))
    except accounts.AuthError as error:
        _fail(error)
    return {"ok": True}


@router.post("/api/auth/login")
def login(body: LoginRequest, request: Request, response: Response):
    try:
        _start_session(request, response, accounts.login(body.email, body.password, body.code))
    except accounts.AuthError as error:
        raise HTTPException(status_code=401, detail=str(error))
    return {"ok": True}


@router.post("/api/auth/password")
def password_step(body: PasswordRequest):
    """Sign-in step 1: check email + password, then the browser shows the 6-digit code screen."""
    try:
        return {"token": accounts.check_password(body.email, body.password)}
    except accounts.AuthError as error:
        raise HTTPException(status_code=401, detail=str(error))


@router.post("/api/auth/code")
def code_step(body: CodeRequest, request: Request, response: Response):
    """Sign-in step 2: the 6-digit authenticator code."""
    try:
        _start_session(request, response, accounts.check_code(body.token, body.code))
    except accounts.AuthError as error:
        raise HTTPException(status_code=401, detail=str(error))
    return {"ok": True}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response):
    accounts.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/api/admin/users")
def users(request: Request):
    _admin(request)
    return {"users": accounts.list_users(), "mail": accounts.mail_configured()}


@router.post("/api/admin/users")
def add_user(body: InviteRequest, request: Request):
    """Invite (or re-invite) someone: makes their setup link and emails it with the QR code."""
    _admin(request)
    try:
        email, token, secret = accounts.invite(body.email, body.role)
    except accounts.AuthError as error:
        _fail(error)
    base = os.environ.get("APP_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    link = f"{base}/?invite={token}"
    sent, message = accounts.send_invite_email(email, link, secret)  # the secret goes in the email only
    return {"email": email, "link": link, "emailed": sent, "message": message}


@router.post("/api/admin/users/{email}/disable")
def disable(email: str, body: DisableRequest, request: Request):
    _admin(request)
    try:
        accounts.set_disabled(email, body.disabled)
    except accounts.AuthError as error:
        _fail(error)
    return {"ok": True}


@router.delete("/api/admin/users/{email}")
def delete_user(email: str, request: Request):
    _admin(request)
    try:
        accounts.remove(email)
    except accounts.AuthError as error:
        _fail(error)
    return {"ok": True}
