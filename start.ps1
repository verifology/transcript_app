# Porneste aplicatia. Fara argumente: accesibila de oriunde (tunel Cloudflare + cod QR).
#   .\start.ps1          -> acces de oriunde (internet)
#   .\start.ps1 --lan    -> doar in Wi-Fi-ul de acasa
#   .\start.ps1 --local  -> doar pe laptop
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) {
    python -m venv .venv
    .\.venv\Scripts\python -m pip install --upgrade pip
}
.\.venv\Scripts\pip install -q -r requirements.txt
# yt-dlp se actualizeaza des ca sa tina pasul cu schimbarile platformelor
.\.venv\Scripts\pip install -q --upgrade "yt-dlp[default,curl-cffi]"
.\.venv\Scripts\python run.py @args
