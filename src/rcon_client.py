"""Client RCON untuk mengirim command ke server Minecraft.

RCON adalah protokol TCP khusus admin Minecraft. Modul ini menambahkan:
- dry-run (tidak menyentuh server sama sekali, hanya mengembalikan teks);
- retry dengan jeda bertambah (0.5s, 1s, ...) saat koneksi putus;
- lock agar dua thread tidak memakai koneksi yang sama bersamaan;
- password disembunyikan dari repr/log.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from contextlib import suppress
from typing import Self

from config import Settings
from errors import RconError
from logging_setup import log_event


class _SocketRcon:
    """Klien RCON berbasis socket murni yang aman di semua thread."""

    _SERVERDATA_EXECCOMMAND = 2
    _SERVERDATA_AUTH = 3

    def __init__(self, host: str, password: str, port: int = 25575, timeout: float = 5.0):
        self.host = host
        self.password = password
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._req_id = 0

    def connect(self) -> None:
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.settimeout(self.timeout)
        req_id = self._send(self._SERVERDATA_AUTH, self.password)
        resp_id, resp_type, _ = self._recv()
        if resp_type == 0:
            resp_id, _, _ = self._recv()
        if resp_id == -1 or resp_id != req_id:
            self.disconnect()
            raise ConnectionError("Autentikasi RCON ditolak (password salah)")

    def command(self, command: str) -> str:
        if self._sock is None:
            raise ConnectionError("RCON belum terhubung")
        self._send(self._SERVERDATA_EXECCOMMAND, command)
        _, _, body = self._recv()
        return body

    def disconnect(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            with suppress(Exception):
                sock.close()

    def _send(self, packet_type: int, payload: str) -> int:
        assert self._sock is not None
        self._req_id += 1
        data = payload.encode("utf-8")
        packet = struct.pack("<ii", self._req_id, packet_type) + data + b"\x00\x00"
        self._sock.sendall(struct.pack("<i", len(packet)) + packet)
        return self._req_id

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("Koneksi RCON ditutup oleh server")
            buf.extend(chunk)
        return bytes(buf)

    def _recv(self) -> tuple[int, int, str]:
        (length,) = struct.unpack("<i", self._recv_exact(4))
        payload = self._recv_exact(length)
        req_id, resp_type = struct.unpack("<ii", payload[:8])
        body = payload[8:-2].decode("utf-8", errors="replace")
        return req_id, resp_type, body


class RconClient:
    """Pembungkus klien RCON yang aman dipakai berulang kali di semua thread."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 25575,
        password: str = "123",
        timeout: int = 5,
        dry_run: bool = False,
        retries: int = 2,
        backoff_base: float = 0.5,
        logger=None,
    ):
        """Inisialisasi klien RCON dengan konfigurasi koneksi dan retry."""
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = timeout
        self.dry_run = dry_run
        self.retries = max(0, retries)
        self.backoff_base = backoff_base
        self.logger = logger
        self._client: _SocketRcon | None = None
        self._lock = threading.Lock()
        self._sleep = time.sleep  # mudah diganti di test agar tidak menunggu lama

    def __repr__(self) -> str:
        """Kembalikan representasi string ``RconClient`` tanpa menampilkan password."""
        return (
            f"RconClient(host={self.host!r}, port={self.port}, password='***', "
            f"dry_run={self.dry_run})"
        )

    __str__ = __repr__

    @classmethod
    def from_settings(
        cls, settings: Settings, *, dry_run: bool = False, logger=None, retries: int = 2
    ) -> RconClient:
        """Buat instance ``RconClient`` dari objek ``Settings``."""
        rcon = settings.minecraft_rcon
        return cls(
            host=rcon.alamat,
            port=rcon.port,
            password=rcon.kata_sandi,
            timeout=rcon.batas_waktu,
            dry_run=dry_run,
            retries=retries,
            logger=logger,
        )

    def connect(self) -> RconClient:
        """Buka koneksi RCON (tidak melakukan apa pun saat dry-run)."""
        if self.dry_run:
            return self
        try:
            client = _SocketRcon(self.host, self.password, port=self.port, timeout=self.timeout)
            client.connect()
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
        """Buka koneksi RCON saat memasuki blok ``with``."""
        return self.connect()

    def __exit__(self, exc_type, exc, tb) -> None:
        """Tutup koneksi RCON saat keluar dari blok ``with``."""
        self.disconnect()

    def _ensure_connected(self) -> None:
        """Pastikan koneksi RCON aktif sebelum mengirim command."""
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
