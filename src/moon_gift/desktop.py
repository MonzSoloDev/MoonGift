"""Mode aplikasi desktop: jendela native (pywebview) membungkus Web UI lokal.

Server FastAPI dijalankan di thread latar pada port bebas, lalu pywebview
membuka jendela yang mengarah ke server tersebut.
"""

from __future__ import annotations

import socket
import threading
import time
from contextlib import suppress

from moon_gift.api import create_app
from moon_gift.app import GiftService


def _free_port() -> int:
    """Minta sistem operasi memilih port localhost yang sedang tidak terpakai."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> None:
    try:
        import uvicorn, webview
    except ImportError:  # dependensi opsional (extra [desktop])
        raise SystemExit("Desktop mode membutuhkan pywebview: pip install 'moon-gift[desktop]'")


    port, service = _free_port(), GiftService()
    config = uvicorn.Config(
        create_app(service),
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="moon-gift-api", daemon=True)
    thread.start()

    # Tunggu sebentar sampai server siap menerima permintaan.
    for _ in range(100):
        if server.started: break
        time.sleep(0.05)

    window = None
    try:
        window = webview.create_window(
            "Moon Gift", f"http://127.0.0.1:{port}/", width=1100, height=750
        )

        def _shutdown_from_ui() -> None:
            """Hentikan server dan tutup jendela saat /api/shutdown dipanggil."""
            server.should_exit = True
            if window is not None:
                with suppress(Exception):
                    window.destroy()

        service.add_shutdown_hook(_shutdown_from_ui)
        webview.start()
    finally:
        # Pastikan server dan koneksi RCON ditutup saat jendela ditutup.
        server.should_exit = True
        with suppress(Exception): service.rcon.disconnect()
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
