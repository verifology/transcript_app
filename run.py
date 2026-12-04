"""Start the transcript app and make it reachable from the phone — also outside the home Wi-Fi.

    python run.py            # internet access via a Cloudflare tunnel (default)
    python run.py --lan      # only on the home Wi-Fi, no tunnel
    python run.py --local    # only on this laptop

The server always listens on 127.0.0.1 in tunnel mode, so nothing on the laptop is exposed
except this app, and only through the tunnel. A QR code with the login link is printed.

Fixed address (optional): create a named tunnel in Cloudflare Zero Trust and set
CLOUDFLARE_TUNNEL_TOKEN and PUBLIC_URL (e.g. https://transcript.yourdomain.com).
"""
from __future__ import annotations

import argparse
import atexit
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
TUNNEL_PROCS: list[subprocess.Popen] = []


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def cloudflared_path() -> str:
    found = shutil.which("cloudflared")
    if found:
        return found
    system, machine = platform.system().lower(), platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64"
    if system == "windows":
        name, asset = "cloudflared.exe", f"cloudflared-windows-{arch}.exe"
    elif system == "linux":
        name, asset = "cloudflared", f"cloudflared-linux-{arch}"
    else:
        sys.exit("Instaleaza cloudflared (brew install cloudflared) si porneste din nou.")
    exe = BIN_DIR / name
    if not exe.exists():
        BIN_DIR.mkdir(exist_ok=True)
        url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{asset}"
        print(f"Descarc cloudflared (o singura data) de la {url} ...")
        tmp = exe.with_suffix(".part")
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(exe)
        exe.chmod(0o755)
    return str(exe)


def _try_tunnel(exe: str, port: int, token: str | None, public_url: str | None):
    """Start cloudflared once. Returns (process, url) or (None, last log lines)."""
    from collections import deque

    if token and public_url:
        cmd = [exe, "tunnel", "--no-autoupdate", "run", "--token", token]
    else:
        cmd = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    found = threading.Event()
    log: deque[str] = deque(maxlen=8)
    result = {"url": public_url.rstrip("/") if token and public_url else None}

    def reader():
        for line in proc.stdout:  # keep draining so cloudflared never blocks
            log.append(line.rstrip())
            if result["url"] is None:
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m and "api.trycloudflare" not in m.group(0):
                    result["url"] = m.group(0)
            if result["url"] and "Registered tunnel connection" in line:
                found.set()
        found.set()  # process exited

    threading.Thread(target=reader, daemon=True).start()
    found.wait(60)
    if proc.poll() is None and result["url"] and (found.is_set()):
        return proc, result["url"]
    proc.terminate()
    return None, list(log)


def start_tunnel(port: int) -> str:
    import time

    exe = cloudflared_path()
    token, public_url = os.environ.get("CLOUDFLARE_TUNNEL_TOKEN"), os.environ.get("PUBLIC_URL")
    last_log: list[str] = []
    for attempt in range(1, 4):
        proc, out = _try_tunnel(exe, port, token, public_url)
        if proc:
            TUNNEL_PROCS.append(proc)
            atexit.register(proc.terminate)
            wait_until_public(out)
            return out
        last_log = out
        if attempt < 3:
            print(f"  Cloudflare nu a raspuns (incercarea {attempt}/3). Reincerc in {10 * attempt}s ...", flush=True)
            time.sleep(10 * attempt)
    print("\nUltimele mesaje de la cloudflared:")
    for line in last_log:
        print("   ", line)
    sys.exit("\nTunelul Cloudflare nu a pornit dupa 3 incercari. Mai incearca peste cateva minute "
             "(serviciul gratuit limiteaza uneori pornirile dese) sau foloseste .\\start.ps1 --lan intre timp.")


def _dns_exists(host: str) -> bool:
    """Ask Cloudflare's DNS-over-HTTPS directly (bypasses the laptop's/router's DNS cache)."""
    import json

    req = urllib.request.Request(
        f"https://cloudflare-dns.com/dns-query?name={host}&type=A", headers={"accept": "application/dns-json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
        return data.get("Status") == 0 and any(a.get("type") == 1 for a in data.get("Answer", []))
    except Exception:  # noqa: BLE001
        return False


def wait_until_public(url: str, timeout: float = 300) -> None:
    """A new trycloudflare address can take a few minutes to appear in DNS. If the phone opens it
    too early it caches 'site not found', so only show the QR code once the address exists."""
    import time

    host = url.split("://", 1)[1].split("/", 1)[0]
    start = time.time()
    print("Astept ca adresa sa devina activa pe internet (de obicei sub 3 minute) ", end="", flush=True)
    while time.time() - start < timeout:
        if _dns_exists(host):
            print(" gata.", flush=True)
            time.sleep(5)  # let the record reach the other Cloudflare resolvers too
            return
        print(".", end="", flush=True)
        time.sleep(10)
    print("\n  Atentie: adresa inca nu e vizibila in DNS. Daca nu se deschide pe telefon, mai asteapta"
          " 1-2 minute, apoi activeaza si dezactiveaza modul avion si incearca din nou.", flush=True)


def print_access(url: str, key: str) -> None:
    login = f"{url}/login?key={quote(key)}"
    print("\n" + "=" * 64)
    print("  Aplicatia de transcriere ruleaza.")
    print(f"\n  Adresa:        {url}")
    print(f"  Cheie acces:   {key}")
    print("\n  Scaneaza codul QR cu telefonul (intra direct, fara parola):\n")
    try:
        import qrcode

        qr = qrcode.QRCode(border=2)
        qr.add_data(login)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception:  # noqa: BLE001
        print(f"  {login}")
    print(f"  Sau deschide: {login}")
    print("\n  Opreste cu Ctrl+C.")
    print("=" * 64 + "\n", flush=True)


def main() -> None:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group()
    g.add_argument("--lan", action="store_true", help="doar in reteaua Wi-Fi de acasa")
    g.add_argument("--local", action="store_true", help="doar pe acest laptop")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    args = p.parse_args()

    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")

    import uvicorn

    import server

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    config = uvicorn.Config(server.app, host=host, port=args.port, log_level="warning",
                            proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    srv = uvicorn.Server(config)
    threading.Thread(target=srv.run, daemon=True).start()

    # time.sleep (unlike Event.wait) is interrupted by Ctrl+C on Windows.
    import time

    try:
        if args.local:
            url = f"http://127.0.0.1:{args.port}"
        elif args.lan:
            url = f"http://{lan_ip()}:{args.port}"
        else:
            print("Pornesc tunelul catre internet ...")
            url = start_tunnel(args.port)
        print_access(url, server.ACCESS_KEY)
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    shutdown(srv)


def shutdown(srv) -> None:
    print("\nOpresc aplicatia ...", flush=True)
    srv.should_exit = True
    for proc in TUNNEL_PROCS:
        try:
            proc.terminate()
            proc.wait(5)
        except Exception:  # noqa: BLE001
            proc.kill()
    print("Oprit.", flush=True)
    # Exit immediately: a running transcription (worker thread) would otherwise keep Python alive.
    os._exit(0)


if __name__ == "__main__":
    main()
