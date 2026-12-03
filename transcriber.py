"""Download a TikTok video's audio and transcribe it with faster-whisper.

Usage (CLI):
    python transcriber.py <tiktok-link> [-o out.txt] [--model small] [--language ro]
"""
from __future__ import annotations

import argparse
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

import yt_dlp

BASE_DIR = Path(__file__).resolve().parent
COOKIES_FILE = BASE_DIR / "cookies.txt"  # optional, Netscape format, exported from a logged-in browser

DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "small")
DEFAULT_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")
DEFAULT_COMPUTE = os.environ.get("WHISPER_COMPUTE", "int8")

TIKTOK_RE = re.compile(r"https?://(?:[\w-]+\.)?tiktok\.com/\S+", re.IGNORECASE)
PHOTO_RE = re.compile(r"(tiktok\.com/@[^/]+)/photo/(\d+)", re.IGNORECASE)

# Browser-like headers; combined with curl_cffi impersonation this avoids most blocks.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ro-RO,ro;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.tiktok.com/",
}


class TranscriptError(Exception):
    pass


@dataclass
class Transcript:
    url: str
    video_id: str
    author: str
    description: str
    language: str
    duration: float
    text: str

    def to_txt(self) -> str:
        lines = [
            f"Link: {self.url}",
            f"Autor: {self.author}",
            f"Descriere: {self.description}",
            f"Durata: {self.duration:.0f}s | Limba detectata: {self.language}",
            "",
            "TRANSCRIPT",
            "-" * 40,
            self.text.strip() or "(nu a fost detectata vorbire in audio)",
            "",
        ]
        return "\n".join(lines)

    @property
    def filename(self) -> str:
        return f"transcript_tiktok_{self.video_id}.txt"


def extract_url(text: str) -> str:
    """Pull the first TikTok URL out of arbitrary shared text."""
    m = TIKTOK_RE.search(text or "")
    if not m:
        raise TranscriptError("Nu am gasit un link TikTok valid.")
    return m.group(0).rstrip(".,;)!\"'")


def _ydl_opts(outtmpl: str, impersonate: bool) -> dict:
    opts = {
        "outtmpl": outtmpl,
        "format": "bestaudio/best",
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "noplaylist": True,
        "http_headers": HEADERS,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
        "socket_timeout": 30,
        "sleep_interval_requests": 1,
    }
    if impersonate:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        opts["impersonate"] = ImpersonateTarget.from_str("chrome")
    if COOKIES_FILE.exists():
        opts["cookiefile"] = str(COOKIES_FILE)
    return opts


def _resolve(url: str) -> str:
    """Expand short links (vm./vt.tiktok.com) and map photo posts to /video/ so yt-dlp accepts them."""
    if PHOTO_RE.search(url):
        return PHOTO_RE.sub(r"\1/video/\2", url).split("?")[0]
    if re.search(r"//(vm|vt)\.tiktok\.com/", url) or "/t/" in url:
        try:
            from curl_cffi import requests as creq

            r = creq.get(url, impersonate="chrome", allow_redirects=True, timeout=20)
            final = str(r.url)
            if "tiktok.com" in final:
                return _resolve(final) if PHOTO_RE.search(final) else final.split("?")[0]
        except Exception:
            pass  # let yt-dlp resolve it itself
    return url


def download_audio(url: str, workdir: Path) -> tuple[Path, dict]:
    """Download audio with escalating fallbacks to avoid platform blocks."""
    target = _resolve(url)
    last_err: Exception | None = None
    attempts = [(target, True), (target, False), (url, True)]
    for i, (u, imp) in enumerate(attempts):
        try:
            with yt_dlp.YoutubeDL(_ydl_opts(str(workdir / "%(id)s.%(ext)s"), imp)) as ydl:
                info = ydl.extract_info(u, download=True)
                path = Path(ydl.prepare_filename(info))
                if not path.exists():
                    found = list(workdir.glob(f"{info['id']}.*"))
                    if not found:
                        raise TranscriptError("Descarcarea nu a produs niciun fisier.")
                    path = found[0]
                return path, info
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(1.5 * (i + 1) + random.random())
    raise TranscriptError(f"Nu am putut descarca clipul: {last_err}")


_model = None
_model_lock = threading.Lock()


def get_model(name: str = DEFAULT_MODEL):
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            _model = WhisperModel(name, device=DEFAULT_DEVICE, compute_type=DEFAULT_COMPUTE)
        return _model


def transcribe(link_or_text: str, language: str | None = None) -> Transcript:
    url = extract_url(link_or_text)
    workdir = Path(tempfile.mkdtemp(prefix="tt_"))
    try:
        audio, info = download_audio(url, workdir)
        model = get_model()
        segments, tinfo = model.transcribe(
            str(audio), language=language, vad_filter=True, beam_size=5
        )
        text = " ".join(s.text.strip() for s in segments)
        return Transcript(
            url=url,
            video_id=str(info.get("id", "necunoscut")),
            author=info.get("uploader") or info.get("channel") or "",
            description=(info.get("description") or info.get("title") or "").strip(),
            language=tinfo.language,
            duration=float(info.get("duration") or tinfo.duration or 0),
            text=text,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Transcript TikTok -> .txt")
    p.add_argument("link")
    p.add_argument("-o", "--output", help="fisier .txt (implicit: transcript_tiktok_<id>.txt)")
    p.add_argument("--language", help="cod limba, ex. ro / en (implicit: autodetect)")
    args = p.parse_args()

    t = transcribe(args.link, language=args.language)
    out = Path(args.output or t.filename)
    out.write_text(t.to_txt(), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(t.to_txt())
    print(f"Salvat in: {out.resolve()}")


if __name__ == "__main__":
    main()
