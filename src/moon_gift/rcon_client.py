"""Client RCON untuk mengirim command ke server Minecraft.

RCON adalah protokol TCP khusus admin Minecraft. Modul ini menambahkan:
- dry-run (tidak menyentuh server sama sekali, hanya mengembalikan teks);
- retry dengan jeda bertambah (0.5s, 1s, ...) saat koneksi putus;
- lock agar dua thread tidak memakai koneksi yang sama bersamaan;
- password disembunyikan dari repr/log.
"""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from typing import Self

import mcrcon

from moon_gift.config import Settings
from moon_gift.errors import RconError
from moon_gift.logging_setup import log_event


class RconClient:
    """Pembungkus ``mcrcon.MCRcon`` yang aman dipakai berulang kali."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 25575,
        password: str = "123",
        timeout: float = 5.0,
        dry_run: bool = False,
        retries: int = 2,
        backoff_base: float = 0.5,
        logger=None,
    ):
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = timeout
        self.dry_run = dry_run
        self.retries = max(0, retries)
        self.backoff_base = backoff_base
        self.logger = logger
        self._client: mcrcon.MCRcon | None = None
        self._lock = threading.Lock()
        self._sleep = time.sleep  # mudah diganti di test agar tidak menunggu lama

    def __repr__(self) -> str:
        return (
            f"RconClient(host={self.host!r}, port={self.port}, password='***', "
            f"dry_run={self.dry_run})"
        )

    __str__ = __repr__

    @classmethod
    def from_settings(
        cls, settings: Settings, *, dry_run: bool = False, logger=None, retries: int = 2
    ) -> RconClient:
        rcon = settings.rcon
        return cls(
            host=rcon.host,
            port=rcon.port,
            password=rcon.password,
            timeout=rcon.timeout,
            dry_run=dry_run,
            retries=retries,
            logger=logger,
        )

    def connect(self) -> RconClient:
        """Buka koneksi RCON (tidak melakukan apa pun saat dry-run)."""
        if self.dry_run:
            return self
        try:
            client = mcrcon.MCRcon(self.host, self.password, port=self.port, timeout=self.timeout).connect()
            self._client = client
        except Exception as exc:
            self._client = None
            raise RconError(f"Gagal connect RCON: {exc}") from exc
        return self

    def disconnect(self) -> None:
        """Tutup koneksi jika ada; error saat menutup diabaikan."""
        client, self._client = self._client, None
        if client is not None:
            with suppress(Exception): client.disconnect()



    def __enter__(self) -> Self:
        return self.connect()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.disconnect()

    def _ensure_connected(self) -> None:
        if self._client is None:
            self.connect()

    def command(self, command: str) -> str:
        """Kirim satu command; kalau gagal, coba lagi sesuai ``retries``."""
        if self.dry_run: return f"[DRY-RUN] {command}"

        last_error: Exception | None = None
        with self._lock:
            for attempt in range(self.retries + 1):
                try:
                    self._ensure_connected()
                    return self._client.command(command)
                except Exception as exc:  # noqa: BLE001 - error jaringan bisa macam-macam
                    last_error = exc
                    self.disconnect()
                    if self.logger:
                        log_event(
                            self.logger,
                            "rcon command failed",
                            level=40,
                            command=command,
                            attempt=attempt + 1,
                            error=str(exc),
                        )
                    if attempt < self.retries:
                        # Jeda makin lama setiap percobaan (exponential backoff).
                        self._sleep(self.backoff_base * (2**attempt))
        raise RconError(f"RCON gagal menjalankan command: {command}") from last_error

    run = command  # alias supaya bisa dipanggil client.run("list")

    def ping(self) -> bool:
        """Cek koneksi dengan command ``list``; True jika server menjawab."""
        if self.dry_run:
            return True  # mode dry-run tidak butuh server
        with self._lock:
            try:
                self._ensure_connected()
                self._client.command("list")
                return True
            except Exception:  # noqa: BLE001 - semua kegagalan dianggap tidak sehat
                self.disconnect()
                return False
