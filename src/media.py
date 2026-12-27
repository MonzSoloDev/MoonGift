"""Bantuan penyimpanan file audio unggahan pengguna (lagu & soundboard).

File disimpan di folder media (default ``data/music`` dan ``data/soundboard``)
dengan nama acak yang aman, lalu diputar di browser/Web UI. Format yang
diterima adalah format audio umum (mp3, wav, ogg, m4a, flac, ...). Ukuran
dibatasi agar disk tidak penuh karena unggahan tak sengaja.

Penulisan memakai file sementara + ``os.replace`` supaya file setengah jadi
tidak pernah terlihat oleh pemutar audio.
"""

from __future__ import annotations

import mimetypes
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote
from uuid import uuid4

from errors import MediaError

ALLOWED_AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".wav", ".ogg", ".oga", ".m4a", ".aac", ".flac", ".opus", ".webm"}
)
MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB per file
CHUNK_SIZE = 64 * 1024
STORED_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,120}$")


def audio_extension(filename: str) -> str:
    """Ambil ekstensi audio yang diizinkan dari nama file asli (case-insensitive)."""
    ext = Path(str(filename or "").strip()).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
        raise MediaError(f"Format audio tidak didukung: {filename!r} (pakai salah satu: {allowed})")
    return ext


def validate_stored_name(name: str) -> str:
    """Pastikan nama file tersimpan aman (tanpa folder / ``..``)."""
    value = str(name or "").strip()
    if not value or "/" in value or "\\" in value or ".." in value or not STORED_NAME_RE.match(value):
        raise MediaError(f"Nama file audio tidak valid: {name!r}")
    audio_extension(value)
    return value


def safe_media_path(media_dir: str | Path, name: str) -> Path:
    """Gabungkan folder media + nama file tersimpan dengan pengecekan path."""
    clean = validate_stored_name(name)
    root = Path(media_dir).resolve()
    path = (root / clean).resolve()
    if path.parent != root:
        raise MediaError("Path file audio di luar folder media")
    return path


def save_audio(
    media_dir: str | Path,
    prefix: str,
    filename: str,
    source: BinaryIO,
    *,
    max_bytes: int = MAX_AUDIO_BYTES,
) -> str:
    """Simpan isi file audio secara atomic; kembalikan nama file tersimpan."""
    ext = audio_extension(filename)
    clean_prefix = re.sub(r"[^a-z0-9_-]+", "_", str(prefix or "").lower()).strip("_") or "audio"
    stored_name = f"{clean_prefix[:32]}-{uuid4().hex[:12]}{ext}"
    folder = Path(media_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MediaError(f"Folder media tidak bisa dibuat: {exc}") from exc

    fd, tmp_name = tempfile.mkstemp(prefix=f".{stored_name}.", suffix=".tmp", dir=folder)
    try:
        total = 0
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8")
                total += len(chunk)
                limit_mb = max_bytes // (1024 * 1024)
                if total > max_bytes:
                    raise MediaError(f"Ukuran file audio melebihi batas {limit_mb} MB")
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if total == 0:
            raise MediaError("File audio kosong")
        os.replace(tmp_name, folder / stored_name)
    except MediaError:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise
    except OSError as exc:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise MediaError(f"Gagal menyimpan file audio: {exc}") from exc
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise
    return stored_name


def delete_audio(media_dir: str | Path, name: str | None) -> None:
    """Hapus file audio tersimpan; file yang sudah tidak ada diabaikan."""
    if not name:
        return
    try:
        path = safe_media_path(media_dir, name)
    except MediaError:
        return
    with suppress(OSError):
        path.unlink()


def audio_media_type(name: str) -> str:
    """MIME type untuk respons HTTP audio."""
    guessed, _ = mimetypes.guess_type(str(name or ""))
    return guessed or "application/octet-stream"


def music_audio_url(track_id: str) -> str:
    """Path resource untuk memutar file trek musik."""
    return f"/api/resources/music_audio?id={quote(str(track_id), safe='')}"


def soundboard_audio_url(entry_id: str) -> str:
    """Path resource untuk memutar file soundboard."""
    return f"/api/resources/soundboard_audio?id={quote(str(entry_id), safe='')}"
