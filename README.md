# TikTok Transcript

Primești un link TikTok și obții transcriptul audio în format `.txt`, de pe PC sau de pe telefon.

- **Descărcare:** `yt-dlp` cu impersonare de browser (`curl_cffi`), retry-uri cu backoff și `cookies.txt` opțional, ca să nu fii blocat de platformă. Funcționează cu linkuri scurte (`vm.tiktok.com`), clipuri video și postări foto (slideshow).
- **Transcriere:** `faster-whisper` (implicit modelul `small`, CPU int8), cu detectare automată a limbii.

## Instalare și pornire (Windows)

```powershell
.\start.ps1
```

La prima pornire se creează `.venv`, se instalează dependențele, iar modelul Whisper (~500 MB) se descarcă singur.

## Folosire din linia de comandă

```powershell
.\.venv\Scripts\python transcriber.py "https://vm.tiktok.com/ZN8xRcUhS/" -o transcript.txt
.\.venv\Scripts\python transcriber.py "<link>" --language ro
```

## Folosire de pe telefon

1. Pornește serverul (`.\start.ps1`). În consolă apare adresa, de exemplu `http://192.168.1.10:8000`.
2. Deschide adresa pe telefon (telefonul trebuie să fie în aceeași rețea Wi-Fi). La prima pornire, Windows poate cere permisiune în Firewall: alege **Private networks**.
3. Lipește linkul, apasă **Transcrie**, apoi **Descarcă .txt**. Fișierul poate fi trimis mai departe și cu **Trimite** (meniul de share al telefonului).

### Direct din TikTok, cu „Distribuie” (Android)

Ca aplicația să apară în meniul de share, trebuie instalată ca PWA, iar asta cere HTTPS. Cel mai simplu e un tunel gratuit:

```powershell
winget install Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:8000
```

1. Deschide pe telefon adresa `https://….trycloudflare.com` afișată de cloudflared, în Chrome.
2. Din meniul Chrome alege **Add to Home screen / Install app**.
3. În TikTok: **Distribuie → Copiază linkul**, sau **Distribuie → Mai multe → Transcript**. Transcrierea pornește automat.

Prin tunel aplicația merge și de pe date mobile, nu doar pe Wi-Fi. Adresa `trycloudflare` se schimbă la fiecare pornire.

**iPhone:** deschide adresa în Safari și alege **Share → Add to Home Screen**. Pe iPhone linkul se lipește manual: share target nu e suportat pe iOS.

## Setări (variabile de mediu)

| Variabilă | Implicit | Descriere |
|---|---|---|
| `WHISPER_MODEL` | `small` | `base` e mai rapid, `medium` / `large-v3` dau calitate mai bună, dar sunt mai lente |
| `WHISPER_DEVICE` | `cpu` | `cuda` merge doar dacă CUDA 12 și cuDNN sunt instalate |
| `WHISPER_COMPUTE` | `int8` | pentru `cuda` folosește `float16` |
| `PORT` | `8000` | portul serverului web |

## Dacă TikTok blochează descărcarea

- Actualizează yt-dlp: `.\.venv\Scripts\pip install -U "yt-dlp[default,curl-cffi]"`. `start.ps1` face asta automat.
- Exportă cookie-urile dintr-un browser logat pe TikTok, cu o extensie de tip „Get cookies.txt LOCALLY”, în fișierul `cookies.txt` din folderul proiectului. Fișierul e ignorat de git.
