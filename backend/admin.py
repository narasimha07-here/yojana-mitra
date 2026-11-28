import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .config import ROOT
from .import_review import load, preview_batch, publish_batch
from .monitoring import change_diff, check_sources, recent_changes, review_change, status_rows

router = APIRouter(tags=["Source administration"])
basic = HTTPBasic(auto_error=False)
checks_lock = threading.Lock()
last_manual_run = 0.0
ADMIN_HASH_ROUNDS = 310_000
ADMIN_COOKIE = "ym_admin"
ADMIN_SESSION_SECONDS = 8 * 60 * 60
ADMIN_SESSION_LIMIT = 32
ADMIN_COOKIE_PATH = "/api/admin"
NO_CACHE = {"Cache-Control": "no-store"}
session_lock = threading.Lock()
admin_sessions: dict[str, float] = {}


def password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ADMIN_HASH_ROUNDS)


def load_admin_credentials() -> tuple[str, bytes, bytes] | None:
    name = os.getenv("ADMIN_USERNAME", "")
    try:
        salt_value, hash_value = os.getenv("ADMIN_PASSWORD_HASH", "").split(":", 1)
        salt, expected = bytes.fromhex(salt_value), bytes.fromhex(hash_value)
    except ValueError:
        return None
    if name and len(salt) == 16 and len(expected) == 32:
        return name, salt, expected
    return None


admin_credentials = load_admin_credentials()


def matches_admin(username: str, password: str) -> bool:
    if admin_credentials is None or not 1 <= len(username) <= 40 or not 1 <= len(password) <= 200:
        return False
    name, salt, expected = admin_credentials
    username_ok = hmac.compare_digest(username.encode(), name.encode())
    password_ok = hmac.compare_digest(password_hash(password, salt), expected)
    return username_ok and password_ok


def session_active(request: Request) -> bool:
    token = request.cookies.get(ADMIN_COOKIE, "")
    with session_lock:
        return admin_sessions.get(token, 0) > time.monotonic()


async def require_admin(request: Request):
    if admin_credentials is None:
        raise HTTPException(404, "Source administration is unavailable.", headers=NO_CACHE)
    if session_active(request):
        return
    credentials = await basic(request)
    if credentials and await run_in_threadpool(matches_admin, credentials.username, credentials.password):
        return
    headers = dict(NO_CACHE)
    if "sec-fetch-mode" not in request.headers:
        headers["WWW-Authenticate"] = 'Basic realm="Yojana Mitra"'
    raise HTTPException(401, "Admin sign-in is required.", headers=headers)


class Review(BaseModel):
    decision: Literal["confirmed", "dismissed"]
    note: str = Field(min_length=1, max_length=600)


class BatchReview(BaseModel):
    batch: str = Field(pattern=r"^[a-f0-9]{64}$")


class AdminLogin(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


def require_same_origin(request: Request):
    # Browser cross-origin form submissions must not trigger expensive checks or reviews.
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise HTTPException(403, "Open the review console from this application.")


@router.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(ROOT / "frontend" / "review.html", headers=NO_CACHE)


@router.get("/api/admin/session")
def admin_session(request: Request, response: Response):
    response.headers.update(NO_CACHE)
    return {"configured": admin_credentials is not None, "signed_in": session_active(request)}


@router.post("/api/admin/session", dependencies=[Depends(require_same_origin)])
def admin_login(body: AdminLogin, request: Request, response: Response):
    if admin_credentials is None:
        raise HTTPException(404, "Admin credentials are not configured.", headers=NO_CACHE)
    if not matches_admin(body.username, body.password):
        raise HTTPException(401, "The username or password is incorrect.", headers=NO_CACHE)

    token = secrets.token_urlsafe(32)
    with session_lock:
        now = time.monotonic()
        for expired in [key for key, expiry in admin_sessions.items() if expiry <= now]:
            del admin_sessions[expired]
        admin_sessions.pop(request.cookies.get(ADMIN_COOKIE, ""), None)
        if len(admin_sessions) >= ADMIN_SESSION_LIMIT:
            del admin_sessions[next(iter(admin_sessions))]
        admin_sessions[token] = now + ADMIN_SESSION_SECONDS
    response.set_cookie(
        ADMIN_COOKIE, token, max_age=ADMIN_SESSION_SECONDS, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path=ADMIN_COOKIE_PATH,
    )
    response.headers.update(NO_CACHE)
    return {"signed_in": True}


@router.delete("/api/admin/session", dependencies=[Depends(require_same_origin)])
def admin_logout(request: Request, response: Response):
    with session_lock:
        admin_sessions.pop(request.cookies.get(ADMIN_COOKIE, ""), None)
    response.delete_cookie(
        ADMIN_COOKIE, httponly=True, secure=request.url.scheme == "https",
        samesite="strict", path=ADMIN_COOKIE_PATH,
    )
    response.headers.update(NO_CACHE)
    return {"signed_in": False}


@router.get("/api/admin/monitoring", dependencies=[Depends(require_admin)])
def monitoring_dashboard(request: Request):
    db = request.app.state.database
    return {"sources": status_rows(db), "pending": recent_changes(db, "pending"), "history": recent_changes(db)}


@router.get("/api/admin/imports", dependencies=[Depends(require_admin)])
def imports_preview(request: Request):
    return preview_batch(request.app.state.database)


@router.post("/api/admin/imports/stage", dependencies=[Depends(require_admin), Depends(require_same_origin)])
def imports_stage(request: Request):
    path = ROOT / "data" / "import-review.jsonl"
    if not path.is_file():
        raise HTTPException(404, "No data/import-review.jsonl file was found.")
    try:
        staged, unchanged = load(request.app.state.database, path)
    except (OSError, ValueError):
        raise HTTPException(422, "The review file could not be read. Check the JSONL file or run the import command for details.") from None
    return {"staged": staged, "unchanged": unchanged}


@router.post("/api/admin/imports/publish", dependencies=[Depends(require_admin), Depends(require_same_origin)])
def imports_publish(body: BatchReview, request: Request):
    try:
        return {"published": publish_batch(request.app.state.database, body.batch)}
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@router.get("/api/admin/changes/{change_id}", dependencies=[Depends(require_admin)])
def inspect_change(change_id: int, request: Request):
    try:
        return {"diff": change_diff(request.app.state.database, change_id)}
    except ValueError as error:
        raise HTTPException(404, str(error)) from None


@router.post("/api/admin/changes/{change_id}", dependencies=[Depends(require_admin), Depends(require_same_origin)])
def review(change_id: int, body: Review, request: Request):
    try:
        review_change(request.app.state.database, change_id, body.decision, body.note)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return {"status": body.decision}


@router.post("/api/admin/monitoring/run", dependencies=[Depends(require_admin), Depends(require_same_origin)])
def run_checks(request: Request):
    global last_manual_run
    if not checks_lock.acquire(blocking=False):
        raise HTTPException(409, "A manual source check is in progress.")
    try:
        now = time.monotonic()
        if last_manual_run and now - last_manual_run < 180:
            raise HTTPException(429, "Wait three minutes before starting another manual check.")
        last_manual_run = now
        return check_sources(request.app.state.database)
    finally:
        checks_lock.release()
