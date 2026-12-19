"""Pembacaan dan perubahan settings.json dengan validasi ketat.

File konfigurasi bisa berisi password RCON, jadi:
- password tidak pernah ditampilkan di repr/log;
- setiap perubahan divalidasi dulu sebelum ditulis;
- penulisan memakai atomic write agar file tidak rusak.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from moon_gift.errors import ConfigError
from moon_gift.storage import atomic_write_json, read_json

# Root project = dua tingkat di atas folder src/moon_gift.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "data" / "settings.json"
SCHEMA_VERSION = 1


def resolve_path(value: str | Path) -> Path:
    """Path relatif dianggap relatif terhadap root project, bukan folder aktif."""
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


class RconConfig(BaseModel):
    """Alamat dan password koneksi RCON ke server Minecraft."""

    model_config = ConfigDict(extra="forbid")  # typo nama field langsung ditolak

    host: str = "127.0.0.1"
    port: int = Field(default=25575, ge=1, le=65535)
    password: str = "123"
    timeout: float = Field(default=5.0, gt=0, le=120)

    def __repr__(self) -> str:  # jangan pernah bocorkan password ke log
        return (
            f"RconConfig(host={self.host!r}, port={self.port}, "
            f"password='***', timeout={self.timeout})"
        )

    __str__ = __repr__


class ServerConfig(BaseModel):
    """Alamat Web UI/API (default hanya bisa diakses dari komputer sendiri)."""

    model_config = ConfigDict(extra="forbid")

    web_host: str = "127.0.0.1"
    web_port: int = Field(default=8000, ge=1, le=65535)


class Settings(BaseModel):
    """Seluruh isi settings.json."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    tiktok_username: str = "your_username"
    fetching_gift_id: bool = True
    gift_id_pathfile: str = "data/gift_id.json"
    gift_id_pathfile_backup: str = "data/gift_id_backup.txt"
    rules_pathfile: str = "data/rules.json"
    log_dir: str = "data/logs"
    target_player: str = "@p"
    min_diamond: int = Field(default=0, ge=0)
    ignore_bots: bool = True
    max_queue_size: int = Field(default=1000, ge=1)
    rate_limit_per_second: float = Field(default=10.0, gt=0)
    cooldown_seconds: int = Field(default=0, ge=0)
    livechat_enabled: bool = True
    livechat_to_minecraft: bool = False
    soundboard_pathfile: str = "data/soundboard.json"
    soundboard_media_dir: str = "data/soundboard"
    music_pathfile: str = "data/music.json"
    music_media_dir: str = "data/music"
    plugins_dir: str = "plugins"
    plugin_state_pathfile: str = "data/plugins.json"
    plugin_hub_url: str = "http://127.0.0.1:8000/hub"
    website_dir: str = "data/website"
    rcon: RconConfig = Field(default_factory=RconConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    @model_validator(mode="before")
    @classmethod
    def drop_obsolete_fields(cls, data):
        # plugin_hub_dir sudah dihapus bersama website statis lama; abaikan
        # diam-diam agar settings.json lama tetap bisa dibaca.
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if key != "plugin_hub_dir"}
        return data

    @field_validator("tiktok_username")
    @classmethod
    def clean_username(cls, value: str) -> str:
        # Pengguna sering mengetik "@nama"; simpan tanpa @ dan tanpa spasi.
        value = value.strip().lstrip("@")
        if any(ch.isspace() for ch in value): raise ValueError("tiktok_username tidak boleh mengandung spasi")
        return value

    @field_validator("target_player")
    @classmethod
    def clean_target_player(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ch in value for ch in "\r\n\x00"): raise ValueError("target_player tidak valid")
        return value


def _deep_merge(base: dict, patch: dict) -> dict:
    """Gabungkan dua dict bertingkat; nilai di ``patch`` menang."""
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict): result[key] = _deep_merge(result[key], value)
        else: result[key] = value
    return result


class ConfigManager:
    """Baca/ubah settings.json dengan aman (lock, validasi, atomic write)."""

    def __init__(self, config_path: str | Path | None = None):
        # Urutan prioritas: argumen pemanggil -> env MOON_GIFT_SETTINGS -> default.
        env_path = os.environ.get("MOON_GIFT_SETTINGS")
        if config_path is None: config_path = env_path or DEFAULT_SETTINGS_PATH
        self.file_path = Path(config_path)
        self._lock = threading.RLock()

    def load(self) -> Settings:
        """Baca file lalu validasi; semua kegagalan dibungkus ConfigError."""
        try:
            raw = read_json(self.file_path)
        except Exception as e: raise ConfigError(f"Settings tidak bisa dibaca ({e})")

        if raw is None: raw = {}
        if not isinstance(raw, dict): raise ConfigError("settings.json harus berupa JSON")
        try:
            return Settings.model_validate(raw)
        except ValidationError as exc: raise ConfigError("Settings tidak valid", detail=exc.errors())

    def save(self, settings: Settings) -> None:
        """Tulis settings ke disk secara atomic."""
        with self._lock:
            atomic_write_json(self.file_path, settings.model_dump(mode="json"))

    def ensure_exists(self) -> Settings:
        """Kalau file belum ada, buat berisi nilai default; lalu kembalikan isinya."""
        with self._lock:
            if not self.file_path.exists():
                self.save(Settings())
                return Settings()
            return self.load()

    def update(self, patch: dict[str, Any]) -> Settings:
        """Terapkan perubahan sebagian (patch) tanpa menghapus field lain."""
        if not isinstance(patch, dict):
            raise ConfigError("Update settings harus berupa object")
        with self._lock:
            try:
                settings = Settings.model_validate(_deep_merge(self.load().model_dump(mode="json"), patch))
            # Validasi gagal = file lama tidak disentuh sama sekali.
            except ValidationError as exc: raise ConfigError("Settings tidak valid", detail=exc.errors())
            self.save(settings)
            return settings
