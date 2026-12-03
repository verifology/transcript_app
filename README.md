# Transcript

Trimiți un link de pe **TikTok, YouTube, Facebook sau X** și primești transcriptul: îl vezi direct pe pagină, sub link, și îl poți descărca ca `.txt`. Aplicația rulează pe laptop și o folosești de pe telefon, de oriunde.

## Pornire

```powershell
.\start.ps1
```

1. Pe ecran apar o adresă `https://….trycloudflare.com`, o **cheie de acces** și un **cod QR**.
2. Scanează codul QR cu telefonul: intri direct, fără parolă, și telefonul rămâne logat.
3. Lipește linkul, apasă **Transcrie**, iar transcriptul apare sub link. De acolo îl poți **copia**, **descărca ca .txt** sau **trimite** din meniul de share al telefonului.

Merge și pe date mobile, nu doar pe Wi-Fi, cât timp laptopul e pornit și `start.ps1` rulează.

| Comandă | Acces |
|---|---|
| `.\start.ps1` | de oriunde, prin internet (tunel Cloudflare) |
| `.\start.ps1 --lan` | doar din Wi-Fi-ul de acasă |
| `.\start.ps1 --local` | doar de pe laptop |

> Adresa `trycloudflare.com` se schimbă la fiecare pornire, deci scanezi din nou codul QR. Cheia de acces rămâne aceeași; e salvată în `.access_key`.
> Pentru o adresă fixă ai nevoie de un domeniu în Cloudflare: creează un *named tunnel* în Cloudflare Zero Trust și setează variabilele `CLOUDFLARE_TUNNEL_TOKEN` și `PUBLIC_URL`.

### Din meniul „Distribuie” (Android)

1. Deschide aplicația în Chrome pe telefon și alege din meniu **Add to Home screen / Install app**.
2. Din TikTok, YouTube, Facebook sau X: **Distribuie → Transcript**. Transcrierea pornește automat.

## Securitate

- Orice pagină și orice cerere cere **cheia de acces**. Telefonul o păstrează într-un cookie `httpOnly` valabil 90 de zile.
- După 10 încercări greșite de cheie, accesul se blochează 15 minute pentru IP-ul respectiv.
- Aplicația face **un singur lucru**: transcrie linkuri de pe cele 4 platforme. Orice alt link e refuzat înainte de a fi deschis, iar yt-dlp are voie să folosească doar extractoarele acestor platforme. Nu are acces la fișierele laptopului, nu are documentație API expusă și nu are endpoint-uri de administrare.
- În modul internet, serverul ascultă doar pe `127.0.0.1`, deci e accesibil numai prin tunel, nu și direct din rețea.
- Pe telefon funcționează butonul **Ieșire**. Ca să schimbi cheia, șterge `.access_key` și repornește aplicația.

## Cum funcționează

- **YouTube:** dacă videoul are subtitrări în limba lui, aplicația le folosește și termină în câteva secunde. Altfel transcrie audio.
- **Celelalte platforme:** descarcă audio cu `yt-dlp`, apoi transcrie cu `faster-whisper` (modelul `small` pe CPU, aproximativ de 2–3 ori mai repede decât durata clipului).
- Limite de protecție:
  - maximum 60 de minute de audio și 300 MB per clip;
  - înregistrările de live-uri fără durată cunoscută sunt refuzate;
  - cel mult 5 transcrieri în așteptare.
- Modelul se descarcă din memorie după 5 minute de pauză, ca să elibereze RAM-ul.

## Linie de comandă

```powershell
.\.venv\Scripts\python transcriber.py "https://youtu.be/..." -o transcript.txt
.\.venv\Scripts\python transcriber.py "<link>" --language ro
```

## Setări (variabile de mediu)

| Variabilă | Implicit | Descriere |
|---|---|---|
| `WHISPER_MODEL` | `small` | `base` e mai rapid și folosește mai puțină memorie; `medium` dă calitate mai bună |
| `MAX_WHISPER_MINUTES` | `60` | durata maximă a audio transcris |
| `MAX_DOWNLOAD_MB` | `300` | dimensiunea maximă descărcată |
| `TRANSCRIPT_KEY` | generată | cheia de acces; implicit se generează și se salvează în `.access_key` |
| `PORT` | `8000` | portul local |

## Dacă o platformă blochează descărcarea

- `start.ps1` actualizează automat `yt-dlp` la fiecare pornire.
- Pentru clipuri care cer login (de exemplu Facebook privat): exportă cookie-urile dintr-un browser logat, cu o extensie de tip „Get cookies.txt LOCALLY”, în `cookies.txt` din folderul proiectului. Fișierul e ignorat de git.
