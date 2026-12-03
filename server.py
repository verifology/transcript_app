"""Phone-friendly web interface: send a TikTok link, get the transcript as .txt.

Run:  python server.py        (listens on 0.0.0.0:8000)
Open on the phone: http://<PC-IP>:8000  (same Wi-Fi) or via a tunnel (see README).
"""
from __future__ import annotations

import os
import socket
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import transcriber

BASE_DIR = Path(__file__).resolve().parent
STATIC = BASE_DIR / "static"
OUT_DIR = BASE_DIR / "transcripts"
OUT_DIR.mkdir(exist_ok=True)

app = FastAPI(title="TikTok Transcript")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# One worker: whisper on CPU is heavy, so jobs are processed in order.
executor = ThreadPoolExecutor(max_workers=1)
jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()


def _run(job_id: str, link: str, language: str | None) -> None:
    with jobs_lock:
        jobs[job_id]["status"] = "running"
    try:
        t = transcriber.transcribe(link, language=language)
        path = OUT_DIR / t.filename
        path.write_text(t.to_txt(), encoding="utf-8")
        with jobs_lock:
            jobs[job_id].update(status="done", file=t.filename, preview=t.text[:300])
    except Exception as e:  # noqa: BLE001
        with jobs_lock:
            jobs[job_id].update(status="error", error=str(e))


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
    """Android 'Share' menu lands here (PWA share_target); forward to the page with the link prefilled."""
    from urllib.parse import quote

    shared = " ".join(x for x in (url, text, title) if x)
    return RedirectResponse(f"/?link={quote(shared)}&auto=1")


@app.post("/api/jobs")
def create_job(link: str = Form(...), language: str = Form("")):
    try:
        url = transcriber.extract_url(link)
    except transcriber.TranscriptError as e:
        raise HTTPException(400, str(e))
    job_id = uuid.uuid4().hex[:12]
    with jobs_lock:
        jobs[job_id] = {"status": "queued", "url": url}
    executor.submit(_run, job_id, url, language or None)
    return {"id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Job inexistent")
        return JSONResponse(dict(job))


@app.get("/api/jobs/{job_id}/txt")
def job_txt(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        raise HTTPException(404, "Transcriptul nu este gata")
    return FileResponse(OUT_DIR / job["file"], media_type="text/plain; charset=utf-8", filename=job["file"])


@app.get("/health")
def health():
    return PlainTextResponse("ok")


def _lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    print(f"\n  Deschide pe telefon (aceeasi retea Wi-Fi):  http://{_lan_ip()}:{port}\n")
    # Warm up the model in the background so the first request is faster.
    threading.Thread(target=transcriber.get_model, daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=port)
