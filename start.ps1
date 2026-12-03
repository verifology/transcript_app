# Pornire rapida: creeaza venv-ul (prima data), instaleaza dependentele si porneste serverul.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) {
    python -m venv .venv
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
}
# yt-dlp se actualizeaza des ca sa tina pasul cu schimbarile TikTok
.\.venv\Scripts\pip install -q --upgrade "yt-dlp[default,curl-cffi]"
.\.venv\Scripts\python server.py
