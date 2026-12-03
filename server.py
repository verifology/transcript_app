"""Web interface: send a link, get the transcript (shown on the page + downloadable .txt).

Start it with run.py (which also opens the internet tunnel). Security model:
- Every page/API except the login page needs the access key (stored as an httpOnly cookie).
- The only thing the app can do is run transcriber.transcribe() on whitelisted platforms.
- No file system access, no API docs, nothing else exposed.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import transcriber

BASE_DIR = Path(__file__).resolve().parent
STATIC = BASE_DIR / "static"
OUT_DIR = BASE_DIR / "transcripts"
OUT_DIR.mkdir(exist_ok=True)
KEY_FILE = BASE_DIR / ".access_key"

MAX_PENDING_JOBS = 5
JOB_TTL_SECONDS = 6 * 3600
LOGIN_MAX_FAILS = 10
LOGIN_WINDOW_SECONDS = 15 * 60
COOKIE = "tk"


def load_access_key() -> str:
    key = os.environ.get("TRANSCRIPT_KEY", "").strip()
    if key:
        return key
    if KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
        if key:
            return key
    key = secrets.token_urlsafe(18)
    KEY_FILE.write_text(key, encoding="utf-8")
    return key


ACCESS_KEY = load_access_key()
SESSION_TOKEN = hmac.new(ACCESS_KEY.encode(), b"transcript-session-v1", hashlib.sha256).hexdigest()

app = FastAPI(title="Transcript", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

executor = ThreadPoolExecutor(max_workers=1)  # Whisper is heavy: one job at a time, in order
jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
login_fails: dict[str, deque] = {}

PUBLIC_PATHS = {"/login", "/manifest.webmanifest", "/sw.js", "/health"}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def client_ip(request: Request) -> str:
    # Behind cloudflared every request comes from 127.0.0.1; Cloudflare passes the real IP.
    host = request.client.host if request.client else "?"
    if host == "127.0.0.1":
        return request.headers.get("cf-connecting-ip", host)
    return host


def is_authed(request: Request) -> bool:
    return hmac.compare_digest(request.cookies.get(COOKIE, ""), SESSION_TOKEN)


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if not (path in PUBLIC_PATHS or path.startswith("/static/") or is_authed(request)):
        if path.startswith("/api/"):
            resp = JSONResponse({"detail": "Neautorizat"}, status_code=401)
        else:
            nxt = path + (f"?{request.url.query}" if request.url.query else "")
            resp = RedirectResponse(f"/login?next={quote(nxt)}", status_code=303)
    else:
        resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    if path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- login ----------

def _too_many_fails(ip: str) -> bool:
    q = login_fails.setdefault(ip, deque())
    now = time.time()
    while q and now - q[0] > LOGIN_WINDOW_SECONDS:
        q.popleft()
    return len(q) >= LOGIN_MAX_FAILS


def _safe_next(nxt: str) -> str:
    return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"


def _login_ok(request: Request, nxt: str) -> RedirectResponse:
    resp = RedirectResponse(_safe_next(nxt), status_code=303)
    resp.set_cookie(
        COOKIE, SESSION_TOKEN, max_age=90 * 24 * 3600, httponly=True, samesite="lax",
        secure=request.url.scheme == "https", path="/",
    )
    return resp


def _check_key(request: Request, key: str, nxt: str):
    ip = client_ip(request)
    if _too_many_fails(ip):
        return HTMLResponse(_login_page(nxt, "Prea multe incercari. Incearca din nou peste 15 minute."), 429)
    if hmac.compare_digest(key.strip(), ACCESS_KEY):
        login_fails.pop(ip, None)
        return _login_ok(request, nxt)
    login_fails[ip].append(time.time())
    return HTMLResponse(_login_page(nxt, "Cheie gresita."), 401)


def _login_page(nxt: str, error: str = "") -> str:
    from html import escape

    page = (STATIC / "login.html").read_text(encoding="utf-8")
    return page.replace("{{NEXT}}", escape(_safe_next(nxt), quote=True)).replace("{{ERROR}}", escape(error))


@app.get("/login")
def login_form(request: Request, next: str = "/", key: str = ""):
    if key:  # link from the QR code: /login?key=...
        return _check_key(request, key, next)
    if is_authed(request):
        return RedirectResponse(_safe_next(next), status_code=303)
    return HTMLResponse(_login_page(next))


@app.post("/login")
def login_submit(request: Request, key: str = Form(""), next: str = Form("/")):
    return _check_key(request, key, next)


@app.post("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE, path="/")
    return resp


# ---------- pages ----------

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.get("/share")
def share_target(url: str = "", text: str = "", title: str = ""):
    """Android 'Share' menu lands here (PWA share_target): prefill the link and start."""
    shared = " ".join(x for x in (url, text, title) if x)[:2000]
    return RedirectResponse(f"/?link={quote(shared)}&auto=1", status_code=303)


@app.get("/health")
def health():
    return PlainTextResponse("ok")


# ---------- jobs ----------

def _cleanup_jobs() -> None:
    now = time.time()
    with jobs_lock:
        for jid in [j for j, v in jobs.items() if now - v["created"] > JOB_TTL_SECONDS]:
            jobs.pop(jid, None)


def _run(job_id: str, link: str, language: str | None) -> None:
    def progress(stage: str, pct: float | None) -> None:
        with jobs_lock:
            jobs[job_id].update(status="running", stage=stage, pct=pct)

    progress("Pornesc", None)
    try:
        t = transcriber.transcribe(link, language=language, progress=progress)
        (OUT_DIR / t.filename).write_text(t.to_txt(), encoding="utf-8")
        with jobs_lock:
            jobs[job_id].update(
                status="done", file=t.filename, text=t.text, title=t.title, platform=t.platform,
                language=t.language, source=t.source, duration=t.duration, author=t.author,
            )
    except transcriber.TranscriptError as e:
        with jobs_lock:
            jobs[job_id].update(status="error", error=str(e))
    except Exception as e:  # noqa: BLE001
        with jobs_lock:
            jobs[job_id].update(status="error", error=f"Eroare neasteptata: {type(e).__name__}")


@app.post("/api/jobs")
def create_job(link: str = Form(..., max_length=2000), language: str = Form("", max_length=5)):
    _cleanup_jobs()
    try:
        url, platform = transcriber.extract_url(link)
    except transcriber.TranscriptError as e:
        raise HTTPException(400, str(e))
    if language and not language.isalpha():
        raise HTTPException(400, "Limba invalida")
    with jobs_lock:
        pending = sum(1 for j in jobs.values() if j["status"] in ("queued", "running"))
        if pending >= MAX_PENDING_JOBS:
            raise HTTPException(429, "Sunt deja prea multe transcrieri in asteptare. Incearca putin mai tarziu.")
        ahead = pending
        job_id = secrets.token_urlsafe(12)
        jobs[job_id] = {"status": "queued", "url": url, "platform": platform, "created": time.time(), "ahead": ahead}
    executor.submit(_run, job_id, url, language or None)
    return {"id": job_id, "platform": platform}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Transcrierea nu mai exista (serverul a fost repornit?)")
        return dict(job)


@app.get("/api/jobs/{job_id}/txt")
def job_txt(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        raise HTTPException(404, "Transcriptul nu este gata")
    return FileResponse(OUT_DIR / job["file"], media_type="text/plain; charset=utf-8", filename=job["file"])
