"""Daftar error khusus Moon Gift.

Semua error aplikasi diturunkan dari ``MoonGiftError`` supaya API dan CLI
bisa menangkapnya dengan satu cara. Setiap error punya ``code`` untuk
ditampilkan ke pengguna/mesin dan ``detail`` untuk informasi tambahan.
"""

from __future__ import annotations


class MoonGiftError(Exception):
    """Induk semua error aplikasi (tidak untuk error tak terduga dari Python)."""

    code = "moon_gift_error"

    def __init__(self, message: str, *, code: str | None = None, detail: dict | None = None):
        """Inisialisasi error aplikasi dengan pesan, kode opsional, dan detail tambahan."""
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.detail = detail or {}

    def to_dict(self) -> dict:
        """Bentuk siap-JSON agar mudah dikirim lewat REST API."""
        return {"code": self.code, "message": self.message, "detail": self.detail}


# Di bawah ini error yang lebih spesifik. Semuanya hanya membedakan ``code``
# sehingga pemanggil bisa tahu bagian mana yang bermasalah.
class ConfigError(MoonGiftError):
    """settings.json tidak bisa dibaca atau isinya tidak valid."""

    code = "config_error"


class StorageError(MoonGiftError):
    """Gagal membaca/menulis file data (JSON, backup, dll)."""

    code = "storage_error"


class RuleError(MoonGiftError):
    """Aturan gift -> command tidak valid."""

    code = "rule_error"


class CommandError(MoonGiftError):
    """Command Minecraft kosong, berbahaya, atau tidak ada di whitelist."""

    code = "command_error"


class RconError(MoonGiftError):
    """Koneksi atau pengiriman command ke server Minecraft (RCON) gagal."""

    code = "rcon_error"


class EngineError(MoonGiftError):
    """Mesin TikTok Live gagal start/stop."""

    code = "engine_error"


class NotFoundError(MoonGiftError):
    """Data yang dicari (misalnya rule) tidak ada; API mengubahnya jadi HTTP 404."""

    code = "not_found"


class MoonAPIError(MoonGiftError):
    """Komunikasi dengan layanan MoonAPI gagal atau belum dikonfigurasi."""

    code = "moonapi_error"


class MusicError(MoonGiftError):
    """Trek musik tidak valid, duplikat, dinonaktifkan, atau tidak ditemukan."""

    code = "music_error"


class MediaError(MoonGiftError):
    """File audio unggahan tidak valid, terlalu besar, atau gagal disimpan."""

    code = "media_error"


class WebsiteError(MoonGiftError):
    """File website tidak valid, ZIP rusak, atau gagal mengekstrak website."""

    code = "website_error"
