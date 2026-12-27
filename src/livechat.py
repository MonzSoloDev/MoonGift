"""Penyimpanan live chat TikTok Live di memori.

Chat sifatnya cepat ramai dan tidak perlu disimpan permanen; cukup cincin
(deque) berukuran terbatas. Teks dibersihkan dari karakter kontrol supaya
aman ditampilkan di Web UI maupun diteruskan ke ``say`` Minecraft.
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import UTC, datetime

MAX_MESSAGE_LENGTH = 300
MAX_USERNAME_LENGTH = 64


def _clean(text: object, limit: int) -> str:
    """Buang karakter kontrol, rapikan spasi, lalu potong sesuai batas."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text or "")).split())[:limit]


class LiveChatStore:
    """Riwayat chat terbaru di memori (thread-safe, ukuran terbatas)."""

    def __init__(self, maxlen: int = 200):
        """Inisialisasi penyimpanan chat dengan batas maksimal ``maxlen`` entri."""
        self._items: deque[dict] = deque(maxlen=max(1, int(maxlen)))
        self._lock = threading.Lock()

    def add(self, username: object, message: object, *, timestamp: str | None = None) -> dict | None:
        """Simpan satu chat; pesan kosong diabaikan dan mengembalikan ``None``."""
        text = _clean(message, MAX_MESSAGE_LENGTH)
        if not text: return None
        entry = {"username": _clean(username, MAX_USERNAME_LENGTH).lstrip("@") or "unknown","message": text,"timestamp": timestamp or datetime.now(UTC).isoformat()}
        with self._lock: self._items.append(entry)
        return entry

    def list(self, limit: int = 100) -> list[dict]:
        """Ambil chat terbaru (paling lama dulu), maksimal ``limit`` entri."""
        with self._lock: return list(self._items)[-max(1, int(limit)):]

    def clear(self) -> None:
        """Kosongkan seluruh riwayat chat yang tersimpan."""
        with self._lock: self._items.clear()

    def __len__(self) -> int:
        """Kembalikan jumlah entri chat yang sedang tersimpan."""
        with self._lock: return len(self._items)
