"""Download audio from TikTok / YouTube / Facebook / X and transcribe it.

YouTube: uses the video's own subtitles when available (instant), otherwise Whisper.
Everything else: faster-whisper on the downloaded audio.

Usage (CLI):
    python transcriber.py <link> [-o out.txt] [--language ro]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import yt_dlp

BASE_DIR = Path(__file__).resolve().parent
COOKIES_FILE = BASE_DIR / "cookies.txt"  # optional, Netscape format, exported from a logged-in browser

DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "small")
DEFAULT_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")
DEFAULT_COMPUTE = os.environ.get("WHISPER_COMPUTE", "int8")
# Whisper on CPU runs at ~2-3x realtime; refuse very long audio so a job can't hog the laptop for hours.
MAX_WHISPER_MINUTES = float(os.environ.get("MAX_WHISPER_MINUTES", "60"))
# Free the model's RAM after this many idle seconds (the laptop has 8 GB).
MODEL_IDLE_SECONDS = float(os.environ.get("MODEL_IDLE_SECONDS", "300"))

# Only these hosts are accepted. This (plus the extractor whitelist below) is what stops the
# server from being used to fetch arbitrary URLs.
PLATFORM_HOSTS = {
    "TikTok": ("tiktok.com",),
    "YouTube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "Facebook": ("facebook.com", "fb.watch", "fb.com"),
    "X": ("x.com", "twitter.com", "t.co"),
}
ALLOWED_EXTRACTORS = [
    "TikTok", r"vm\.tiktok",
    "youtube",
    "facebook", "facebook:reel", "FacebookRedirectURL",
    "twitter", "twitter:broadcast", "twitter:card", "twitter:amplify", "twitter:shortener",
]
SHORT_LINK_HOSTS = ("vm.tiktok.com", "vt.tiktok.com", "fb.watch", "t.co")

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
TIKTOK_PHOTO_RE = re.compile(r"(tiktok\.com/@[^/]+)/photo/(\d+)", re.IGNORECASE)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ro-RO,ro;q=0.9,en-US;q=0.8,en;q=0.7",
}

ProgressFn = Callable[[str, float | None], None]


class TranscriptError(Exception):
    pass


@dataclass
class Transcript:
    url: str
    platform: str
    video_id: str
    title: str
    author: str
    language: str
    duration: float
    source: str  # "subtitrari" or "whisper"
    text: str

    def to_txt(self) -> str:
        lines = [
            f"Platforma: {self.platform}",
            f"Link: {self.url}",
            f"Titlu: {self.title}",
            f"Autor: {self.author}",
            f"Durata: {self.duration:.0f}s | Limba: {self.language} | Sursa: {self.source}",
            "",
            "TRANSCRIPT",
            "-" * 40,
            self.text.strip() or "(nu a fost detectata vorbire in audio)",
            "",
        ]
        return "\n".join(lines)

    @property
    def filename(self) -> str:
        safe_id = re.sub(r"[^\w-]", "_", self.video_id)[:40]
        return f"transcript_{self.platform.lower()}_{safe_id}.txt"


def _platform_for_host(host: str) -> str | None:
    host = host.lower().rstrip(".")
    for name, domains in PLATFORM_HOSTS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return None


def extract_url(text: str) -> tuple[str, str]:
    """Find the first supported link in arbitrary shared text. Returns (url, platform)."""
    for m in URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;)!]")
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and not parts.username and not parts.password:
            platform = _platform_for_host(parts.hostname or "")
            if platform:
                return url, platform
    raise TranscriptError("Link nesuportat. Merg linkuri de pe TikTok, YouTube, Facebook si X.")


def _resolve(url: str) -> str:
    """Expand short links ourselves (the generic extractor is disabled) and fix TikTok photo posts."""
    host = (urlsplit(url).hostname or "").lower()
    if host in SHORT_LINK_HOSTS:
        try:
            from curl_cffi import requests as creq

            r = creq.get(url, impersonate="chrome", allow_redirects=True, timeout=20)
            final = str(r.url)
        except Exception as e:  # noqa: BLE001
            raise TranscriptError(f"Nu am putut deschide linkul scurt: {e}")
        if not _platform_for_host(urlsplit(final).hostname or ""):
            raise TranscriptError("Linkul scurt duce catre un site nesuportat.")
        url = final
    if TIKTOK_PHOTO_RE.search(url):  # yt-dlp only knows /video/ URLs; the item id is the same
        url = TIKTOK_PHOTO_RE.sub(r"\1/video/\2", url)
    return url


MAX_DOWNLOAD_MB = float(os.environ.get("MAX_DOWNLOAD_MB", "300"))


def _size_guard(d: dict) -> None:
    """Abort downloads that grow too big — covers streams with unknown duration (e.g. X broadcasts)."""
    if d.get("status") == "downloading" and (d.get("downloaded_bytes") or 0) > MAX_DOWNLOAD_MB * 1024 * 1024:
        raise TranscriptError(
            f"Clipul e prea lung/mare (peste {MAX_DOWNLOAD_MB:.0f} MB). "
            f"Limita pentru transcriere audio este {MAX_WHISPER_MINUTES:.0f} minute."
        )


def _ydl_opts(workdir: Path, impersonate: bool) -> dict:
    opts = {
        "outtmpl": str(workdir / "%(id).60s.%(ext)s"),
        # Audio quality is all we need: prefer audio-only, else the smallest file that has sound.
        "format": "bestaudio/worst[acodec!=none]/best",
        "progress_hooks": [_size_guard],
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "noplaylist": True,
        "playlist_items": "1",
        "allowed_extractors": ALLOWED_EXTRACTORS,
        "http_headers": HEADERS,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
        "socket_timeout": 30,
        "js_runtimes": {"node": {}, "deno": {}},  # YouTube needs a JS runtime
        "max_filesize": 500 * 1024 * 1024,
    }
    if impersonate:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        opts["impersonate"] = ImpersonateTarget.from_str("chrome")
    if COOKIES_FILE.exists():
        opts["cookiefile"] = str(COOKIES_FILE)
    return opts


def _with_retries(fn):
    """Run fn(impersonate) with escalating fallbacks to get past platform blocks."""
    last: Exception | None = None
    for i, imp in enumerate((True, False, True)):
        try:
            return fn(imp)
        except TranscriptError:
            raise
        except Exception as e:  # noqa: BLE001
            inner = (getattr(e, "exc_info", None) or (None, None))[1]
            if isinstance(inner, TranscriptError):  # raised from our progress hook: don't retry
                raise inner
            last = e
            time.sleep(1.5 * (i + 1) + random.random())
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(last)).replace("ERROR: ", "")
    raise TranscriptError(f"Nu am putut descarca: {msg}")


# ---------- YouTube subtitles (fast path) ----------

def _pick_youtube_subs(info: dict, language: str | None) -> tuple[str, dict] | None:
    """Prefer manual subtitles in the video's language, then auto-captions in the original language."""
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    vlang = language or info.get("language")

    def fmt(tracks):
        return next((t for t in tracks if t.get("ext") == "json3"), None)

    candidates: list[tuple[str, list]] = []
    if vlang:
        candidates += [(k, v) for k, v in manual.items() if k.split("-")[0] == vlang]
    orig = [(k, v) for k, v in auto.items() if k.endswith("-orig")]
    candidates += orig
    if vlang:
        candidates += [(k, v) for k, v in auto.items() if k == vlang]
    if not vlang and len(manual) == 1:
        candidates += list(manual.items())
    for lang, tracks in candidates:
        track = fmt(tracks)
        if track:
            return lang.replace("-orig", ""), track
    return None


def _json3_to_text(raw: str) -> str:
    data = json.loads(raw)
    parts = []
    for ev in data.get("events", []):
        seg = "".join(s.get("utf8", "") for s in ev.get("segs", []) or [])
        seg = seg.replace("\n", " ").strip()
        if seg:
            parts.append(seg)
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


# ---------- Whisper model (lazy, unloaded when idle) ----------

_model = None
_model_lock = threading.Lock()
_last_used = 0.0


def get_model():
    global _model, _last_used
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            _model = WhisperModel(DEFAULT_MODEL, device=DEFAULT_DEVICE, compute_type=DEFAULT_COMPUTE)
        _last_used = time.time()
        return _model


def _idle_unloader():
    global _model
    while True:
        time.sleep(30)
        with _model_lock:
            if _model is not None and time.time() - _last_used > MODEL_IDLE_SECONDS:
                _model = None
                import gc

                gc.collect()


threading.Thread(target=_idle_unloader, daemon=True).start()


# ---------- main entry ----------

def transcribe(link_or_text: str, language: str | None = None, progress: ProgressFn | None = None) -> Transcript:
    report = progress or (lambda stage, pct: None)
    url, platform = extract_url(link_or_text)
    report("Deschid linkul", None)
    target = _resolve(url)

    workdir = Path(tempfile.mkdtemp(prefix="tr_"))
    try:
        def fetch(imp: bool):
            """Extract, check, then either read YouTube subtitles or download audio — all in one
            session, because some platforms (TikTok) set cookies during extraction."""
            with yt_dlp.YoutubeDL(_ydl_opts(workdir, imp)) as ydl:
                info = ydl.extract_info(target, download=False)
                if info.get("_type") == "playlist":
                    entries = [e for e in (info.get("entries") or []) if e]
                    if not entries:
                        raise TranscriptError("Postarea nu contine niciun clip.")
                    info = entries[0]
                if info.get("is_live"):
                    raise TranscriptError("Transmisiunile live nu sunt suportate. Incearca dupa ce se termina.")

                if platform == "YouTube":
                    picked = _pick_youtube_subs(info, language)
                    if picked:
                        report("Citesc subtitrarile", None)
                        try:
                            raw = ydl.urlopen(picked[1]["url"]).read().decode("utf-8")
                            text = _json3_to_text(raw)
                            if text:
                                return info, (picked[0], text)
                        except Exception:  # noqa: BLE001
                            pass  # fall back to Whisper

                duration = float(info.get("duration") or 0)
                if not duration and info.get("was_live"):
                    raise TranscriptError(
                        "Inregistrarile de live fara durata cunoscuta nu sunt suportate (de obicei au ore)."
                    )
                if duration > MAX_WHISPER_MINUTES * 60:
                    raise TranscriptError(
                        f"Clipul are {duration / 60:.0f} minute; limita pentru transcriere audio este "
                        f"{MAX_WHISPER_MINUTES:.0f} minute."
                    )
                report("Descarc audio", None)
                ydl.process_ie_result(info, download=True)
                return info, None

        info, subs = _with_retries(fetch)
        duration = float(info.get("duration") or 0)
        meta = dict(
            url=url,
            platform=platform,
            video_id=str(info.get("id", "necunoscut")),
            title=(info.get("title") or "").strip(),
            author=info.get("uploader") or info.get("channel") or "",
            duration=duration,
        )
        if subs:
            return Transcript(language=subs[0], source="subtitrari", text=subs[1], **meta)

        files = [p for p in workdir.iterdir() if p.is_file() and not p.name.endswith((".part", ".ytdl"))]
        if not files:
            raise TranscriptError("Descarcarea nu a produs niciun fisier audio.")
        audio = max(files, key=lambda p: p.stat().st_size)

        report("Pornesc transcrierea", 0)
        model = get_model()
        segments, tinfo = model.transcribe(str(audio), language=language, vad_filter=True, beam_size=5)
        total = tinfo.duration or duration or 0
        texts = []
        for s in segments:
            texts.append(s.text.strip())
            if total:
                report("Transcriu", min(99.0, s.end / total * 100))
        get_model()  # refresh idle timer
        meta["duration"] = duration or float(tinfo.duration or 0)
        return Transcript(language=tinfo.language, source="whisper", text=" ".join(texts), **meta)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Transcript TikTok / YouTube / Facebook / X -> .txt")
    p.add_argument("link")
    p.add_argument("-o", "--output", help="fisier .txt (implicit: transcript_<platforma>_<id>.txt)")
    p.add_argument("--language", help="cod limba, ex. ro / en (implicit: autodetect)")
    args = p.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    try:
        t = transcribe(args.link, language=args.language,
                       progress=lambda st, pct: print(f"  {st}" + (f" {pct:.0f}%" if pct else ""), file=sys.stderr))
    except TranscriptError as e:
        sys.exit(f"Eroare: {e}")
    out = Path(args.output or t.filename)
    out.write_text(t.to_txt(), encoding="utf-8")
    print(t.to_txt())
    print(f"Salvat in: {out.resolve()}")


if __name__ == "__main__":
    main()
