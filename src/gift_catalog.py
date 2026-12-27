"""Katalog gift TikTok: baca, cari, dan perbarui dari data TikTok Live.

Ada dua file:
- ``gift_id.json``        : peta nama gift -> id (dipakai untuk pencarian cepat).
- ``gift_id_backup.txt``  : daftar id, nama, dan harga diamond per baris.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path

from config import Settings, resolve_path
from errors import StorageError
from storage import atomic_write_json

# Contoh baris backup: [7934] -> Heart Me -> (DIAMOND: 1)
BACKUP_LINE_RE = re.compile(r"^\[(\d+)\] -> (.*) -> \(DIAMOND: (\d+)\)$")


class GiftCatalog:
    """Akses katalog gift; cache dipakai agar file tidak dibaca berulang kali."""

    def __init__(self, settings: Settings):
        """Inisialisasi jalur katalog gift dan cache internal."""
        self.gift_ids_path: Path = resolve_path(settings.file_katalog_gift)
        self.backup_path: Path = resolve_path(settings.file_backup_gift)
        self._lock = threading.RLock()
        self._cache: dict[str, int] | None = None
        self._cache_mtime: float | None = None
        self._backup_cache: dict[int, dict] | None = None
        self._backup_mtime: float | None = None

    def load_gift_ids(self, *, use_cache: bool = True) -> dict[str, int]:
        """Baca ``gift_id.json`` menjadi ``{nama: id}``.

        Cache dianggap masih valid selama waktu modifikasi file (mtime) sama.
        """
        with self._lock:
            if not self.gift_ids_path.exists():
                return {}
            try:
                mtime = self.gift_ids_path.stat().st_mtime
                if use_cache and self._cache is not None and self._cache_mtime == mtime:
                    return dict(self._cache)

                with open(self.gift_ids_path, mode="r", encoding="UTF-8") as f:
                    raw = json.load(f)  # baca sekali saja
                if not isinstance(raw, dict):
                    raise StorageError("gift_id.json harus berupa object")

                # JSON memaksa key string; nilai id diubah ke int.
                self._cache = {str(name): int(gift_id) for name, gift_id in raw.items()}
                self._cache_mtime = mtime
                return dict(self._cache)
            except StorageError:
                raise
            except Exception as exc:
                raise StorageError(f"Gagal membaca katalog gift: {exc}") from exc

    def load_backup(self) -> dict[int, dict]:
        """Baca file backup teks menjadi ``{id: {name, diamond_count}}``.

        Baris yang formatnya tidak dikenali cukup dilewati. Hasil di-cache
        berdasarkan mtime agar pencarian katalog tidak membaca disk berulang.
        """
        with self._lock:
            if not self.backup_path.exists():
                return {}
            try:
                mtime = self.backup_path.stat().st_mtime
                if self._backup_cache is not None and self._backup_mtime == mtime:
                    return dict(self._backup_cache)
                matches = (
                    BACKUP_LINE_RE.match(line.strip())
                    for line in self.backup_path.read_text(encoding="utf-8").splitlines()
                )
                self._backup_cache = {
                    int(m[1]): {"name": m[2], "diamond_count": int(m[3])} for m in matches if m
                }
                self._backup_mtime = mtime
                return dict(self._backup_cache)
            except OSError:
                return {}

    def search(self, query: str = "", limit: int = 30) -> list[dict]:
        """Cari gift berdasarkan potongan nama (tidak peka huruf besar/kecil)."""
        rows: list[dict] = []
        needle = query.strip().lower()
        backup = self.load_backup()  # sekali baca untuk semua hasil
        # Urutkan nama agar hasil stabil; harga diamond diambil dari backup bila ada.
        for name, gift_id in sorted(self.load_gift_ids().items(), key=lambda item: item[0].lower()):
            if needle not in name.lower(): continue
            info = backup.get(gift_id)
            rows.append({"name": name,"id": gift_id,"diamond_count": info["diamond_count"] if info else None})
            if len(rows) >= max(1, limit): break
        return rows

    def diamond_count(self, gift_id: int | None = None, gift_name: str | None = None) -> int | None:
        """Cari jumlah diamond berdasarkan id, atau nama (kalau id tidak diberikan)."""
        backup = self.load_backup()
        if gift_id is not None and gift_id in backup: return backup[gift_id]["diamond_count"]
        resolved_id = self.load_gift_ids().get(gift_name) if gift_id is None and gift_name else None
        return backup[resolved_id]["diamond_count"] if resolved_id is not None and resolved_id in backup else None

    def _write_catalog(self, gift_ids: dict[str, int], gifts: list) -> None:
        """Tulis kedua file katalog (blocking; dipanggil lewat thread terpisah)."""
        with self._lock:
            atomic_write_json(self.gift_ids_path, gift_ids)

            # Backup juga ditulis ke file sementara lalu di-replace.
            self.backup_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.backup_path.with_suffix(self.backup_path.suffix + ".tmp")
            with open(tmp_path, mode="w", encoding="UTF-8") as f:
                for gift in gifts:
                    if not isinstance(gift, dict) or "id" not in gift: continue
                    f.write(f"[{gift['id']}] -> {gift.get('name','')} -> (DIAMOND: {gift.get('diamond_count', 0)})\n")
            tmp_path.replace(self.backup_path)
            # Hapus cache karena isi file sudah berubah.
            self._cache, self._cache_mtime = None, None
            self._backup_cache, self._backup_mtime = None, None
            
    async def generate_gift_id(self, all_gift: dict) -> dict:
        """Ubah daftar gift dari TikTok menjadi dua file katalog di atas."""
        gift_ids: dict[str, int] = {}
        for gift in all_gift.get("gifts", []):
            if not isinstance(gift, dict) or "name" not in gift or "id" not in gift: continue
            gift_ids[str(gift["name"])] = int(gift["id"])

        # Tulis file di thread agar event loop (WebSocket/API) tidak macet.
        await asyncio.to_thread(self._write_catalog, gift_ids, all_gift.get("gifts", []))
        return {"count": len(gift_ids), "path": str(self.gift_ids_path)}

    async def refresh_gifts(self, client) -> dict:
        """Ambil daftar gift terbaru lewat client TikTokLive lalu simpan."""
        return await self.generate_gift_id(await client.web.fetch_gift_list())
