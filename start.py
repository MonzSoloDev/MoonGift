#!/usr/bin/env python3
"""Satu pintu untuk menjalankan Moon Gift.

Contoh:
    python start.py                 # Web UI + REST API (default)
    python start.py --port 8080     # ganti port
    python start.py --mode engine   # langsung listener TikTok Live
    python start.py --mode desktop  # aplikasi desktop (pywebview)
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from contextlib import suppress
from pathlib import Path

# Kalau dijalankan langsung (belum di-install sebagai package), tambahkan src/
# ke sys.path supaya `import moon_gift` tetap bekerja.
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from moon_gift.app import GiftService
from moon_gift.config import ConfigManager, Settings
from moon_gift.errors import MoonGiftError


def _port(value: str) -> int:
    """Validator argparse untuk nomor port."""
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port harus berangka dari 1 hingga 65535, tidak boleh yang lain.")
    return port
    


def build_parser() -> argparse.ArgumentParser:
    """Susun semua opsi command line ``start.py``."""
    parser = argparse.ArgumentParser(
        description="Jalankan Moon Gift (TikTok Live gift -> Minecraft command).",
    )
    parser.add_argument(
        "--mode",
        choices=("web", "engine", "desktop"),
        default="web",
        help="web = API + Web UI (default), engine = listener TikTok Live, desktop = pywebview",
    )
    parser.add_argument("--settings", metavar="PATH", help="Lokasi settings.json")
    parser.add_argument("--host", help="Host Web API (override settings/env)")
    parser.add_argument("--port", type=_port, help="Port Web API (override settings/env)")
    parser.add_argument("--username", help="Username TikTok untuk mode engine")
    parser.add_argument("--dry-run", action="store_true", help="Jangan kirim command ke RCON")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Jangan buka browser otomatis pada mode web",
    )
    return parser


def _load_settings(args: argparse.Namespace) -> Settings:
    """Tentukan file settings (argumen/env/default) dan pastikan file ada."""
    if args.settings:
        settings_path = Path(args.settings).expanduser().resolve()
        os.environ["MOON_GIFT_SETTINGS"] = str(settings_path)
    else:
        env_path = os.environ.get("MOON_GIFT_SETTINGS")
        settings_path = (
            Path(env_path).expanduser() if env_path else ROOT / "data" / "settings.json"
        )
    manager = ConfigManager(settings_path)
    return manager.ensure_exists()


def _browser_url(host: str, port: int) -> str:
    """Bentuk URL yang bisa dibuka browser (0.0.0.0 diganti 127.0.0.1)."""
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # alamat IPv6 perlu kurung siku di URL
    return f"http://{host}:{port}/"


def _open_browser_when_ready(host: str, port: int, url: str) -> None:
    """Coba buka browser sampai server benar-benar menerima koneksi."""
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    for _ in range(100):  # sekitar 10 detik
        with suppress(OSError), socket.create_connection((connect_host, port), timeout=0.25):
            webbrowser.open(url)
            return
        time.sleep(0.1)


async def _run_engine(service: GiftService, username: str | None) -> None:
    """Jalankan listener TikTok Live dan tunggu sampai Ctrl+C / SIGTERM."""
    state = await service.start_engine(username)
    print(f"Engine berjalan (status: {state}). Tekan Ctrl+C untuk berhenti.")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await service.stop_engine()


def _run_web(args: argparse.Namespace) -> int:
    """Jalankan server Uvicorn yang melayani API sekaligus Web UI."""
    import uvicorn

    from moon_gift.api import create_app

    service = GiftService(dry_run=args.dry_run)
    settings = service.settings
    host = args.host or os.environ.get("MOON_GIFT_HOST") or settings.server.web_host
    port = args.port or int(os.environ.get("MOON_GIFT_PORT", settings.server.web_port))
    url = _browser_url(host, port)

    print(f"Moon Gift Web UI : {url}")
    print(f"Docs API         : {url}docs")
    print(f"Settings         : {service.config.file_path}")
    if service.api_token:
        print("Auth token       : aktif (MOON_GIFT_API_TOKEN)")
    if args.dry_run:
        print("Mode             : DRY-RUN (RCON tidak disentuh)")
    print("Tekan Ctrl+C untuk berhenti.")

    # Buka browser hanya jika ada tampilan grafis (DISPLAY/WAYLAND_DISPLAY).
    if not args.no_browser and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        threading.Thread(
            target=_open_browser_when_ready,
            args=(host, port, url),
            daemon=True,
        ).start()

    config = uvicorn.Config(
        create_app(service),
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    # Tombol "Matikan program" di Web UI memanggil /api/shutdown -> hook ini.
    service.add_shutdown_hook(lambda: setattr(server, "should_exit", True))
    server.run()
    return 0


def _run_desktop() -> int:
    """Delegasikan mode desktop ke modul terpisah (butuh pywebview)."""
    from moon_gift.desktop import main as desktop_main

    desktop_main()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Titik masuk: baca argumen lalu pilih mode web/engine/desktop."""
    args = build_parser().parse_args(argv)
    try:
        _load_settings(args)
        if args.mode == "web":
            return _run_web(args)
        if args.mode == "desktop":
            return _run_desktop()
        service = GiftService(dry_run=args.dry_run)
        try:
            asyncio.run(_run_engine(service, args.username))
        except KeyboardInterrupt:
            print("\nDihentikan.")
        return 0
    except MoonGiftError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nDihentikan.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
