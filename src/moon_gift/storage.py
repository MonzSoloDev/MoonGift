"""Bantuan penyimpanan file JSON yang aman.

Kenapa tidak langsung ``open(path, "w")``? Kalau listrik mati atau proses
berhenti di tengah penulisan, file bisa kosong/rusak. Di sini data ditulis
ke file sementara dulu, di-flush ke disk, baru menggantikan file asli
(``os.replace``). Cara ini disebut *atomic write*.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from moon_gift.errors import StorageError


def atomic_write_json(path: Path, data: Any) -> None:
    """Tulis ``data`` sebagai JSON tanpa risiko file setengah jadi."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # File sementara dibuat di folder yang sama agar os.replace pasti satu disk.
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="UTF-8") as file:
            json.dump(data, file, indent=4, ensure_ascii=False, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())  # pastikan isi benar-benar sampai ke disk
        os.replace(tmp_name, path)  # ganti file lama dalam satu langkah
    except Exception as exc:
        # Jangan tinggalkan file sementara kalau penulisan gagal.
        with suppress(OSError):
            os.unlink(tmp_name)
        raise StorageError(f"Gagal menulis file {path}: {exc}") from exc


def read_json(path: Path, default: Any = None) -> Any:
    """Baca file JSON; kalau file belum ada kembalikan ``default``.

    Kalau file ada tapi isinya rusak, error diteruskan sebagai StorageError
    agar pemanggil bisa memutuskan backup/refresh.
    """
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, mode="r", encoding="UTF-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError) as exc:
        raise StorageError(f"Gagal membaca file JSON {path}: {exc}") from exc


def backup_corrupt_file(path: Path) -> Path | None:
    """Ubah nama file rusak menjadi ``namafile.bak-<waktu>`` agar tidak hilang."""
    path = Path(path)
    if not path.exists():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = path.with_name(f"{path.name}.bak-{stamp}")
    os.replace(path, target)
    return target
