"""Pembacaan dan perubahan settings.json dengan validasi ketat.

``data/settings.json`` adalah sumber kebenaran seluruh konfigurasi aplikasi.
File konfigurasi bisa berisi password RCON / API key MoonAPI, jadi:
- password/kunci tidak pernah ditampilkan di repr/log;
- setiap perubahan divalidasi dulu sebelum ditulis;
- penulisan memakai atomic write agar file tidak rusak;
- key baru yang belum ada di file otomatis diisi dari default lalu disimpan.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from errors import ConfigError
from storage import atomic_write_json, read_json

# Root project = satu tingkat di atas folder src (fallback untuk
# instalasi editable). Di server, lokasi root bisa diarahkan lewat
# MOON_GIFT_ROOT, atau otomatis memakai current working directory kalau folder
# instalasi package tidak berisi data proyek.
_PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def project_root() -> Path:
    """Kembalikan direktori root proyek berdasarkan env, package, atau direktori kerja."""
    env_root = os.environ.get("MOON_GIFT_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    if PROJECT_ROOT != _PACKAGE_ROOT:
        return PROJECT_ROOT
    if (_PACKAGE_ROOT / "pyproject.toml").is_file() or (_PACKAGE_ROOT / "data").is_dir():
        return _PACKAGE_ROOT
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").is_file() or (cwd / "data").is_dir():
        return cwd
    return _PACKAGE_ROOT


PROJECT_ROOT = _PACKAGE_ROOT
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "data" / "settings.json"
SCHEMA_VERSION = 2


def resolve_path(value: str | Path) -> Path:
    """Path relatif dianggap relatif terhadap root project, bukan folder aktif."""
    path = Path(value)
    return path if path.is_absolute() else project_root() / path


_RCON_KEY_MAP = {
    "host": "alamat",
    "password": "kata_sandi",
    "timeout": "batas_waktu",
}

_SERVER_KEY_MAP = {
    "web_host": "alamat",
    "web_port": "port",
}

_MOONAPI_KEY_MAP = {
    "enabled": "aktif",
    "base_url": "url_dasar",
    "api_key": "kunci_api",
    "timeout": "batas_waktu",
    "retries": "percobaan_ulang",
    "retry_delay": "jeda_retry",
    "health_path": "jalur_health",
    "event_path": "jalur_event",
}

_SETTINGS_KEY_MAP = {
    "schema_version": "versi_skema",
    "tiktok_username": "username_tiktok",
    "fetching_gift_id": "ambil_katalog_gift",
    "gift_id_pathfile": "file_katalog_gift",
    "gift_id_pathfile_backup": "file_backup_gift",
    "rules_pathfile": "file_aturan",
    "log_dir": "folder_log",
    "target_player": "pemain_target",
    "min_diamond": "minimal_diamond",
    "ignore_bots": "abaikan_bot",
    "max_queue_size": "antrean_maksimal",
    "rate_limit_per_second": "batas_perintah_per_detik",
    "cooldown_seconds": "jeda_detik",
    "livechat_enabled": "aktifkan_livechat",
    "livechat_to_minecraft": "kirim_chat_ke_minecraft",
    "soundboard_pathfile": "file_soundboard",
    "soundboard_media_dir": "folder_audio_soundboard",
    "music_pathfile": "file_musik",
    "music_media_dir": "folder_audio_musik",
    "website_dir": "folder_web",
    "website_backup_dir": "folder_backup_website",
    "theme": "tema_dashboard",
    "dashboard_theme": "tema_dashboard",
    "rcon": "minecraft_rcon",
    "server": "server_web",
    "moonapi": "moonapi",
}

# Field plugin yang sudah dihapus dari aplikasi; tetap diabaikan saat membaca
# settings.json lama agar pengguna tidak terkena error migrasi.
_OBSOLETE_SETTINGS_KEYS = frozenset(
    {
        "folder_plugin",
        "file_status_plugin",
        "url_pusat_plugin",
        "plugins_dir",
        "plugin_state_pathfile",
        "plugin_hub_url",
        "plugin_hub_dir",
    }
)


class RconConfig(BaseModel):
    """Alamat dan kata sandi koneksi RCON ke server Minecraft."""

    model_config = ConfigDict(extra="forbid")  # typo nama field langsung ditolak

    alamat: str = "127.0.0.1"
    port: int = Field(default=25575, ge=1, le=65535)
    kata_sandi: str = "123"
    batas_waktu: float = Field(default=5.0, gt=0, le=120)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_keys(cls, data):
        """Konversi kunci lama bahasa Inggris ke kunci bahasa Indonesia."""
        if isinstance(data, dict):
            return {_RCON_KEY_MAP.get(k, k): v for k, v in data.items()}
        return data

    def __repr__(self) -> str:  # jangan pernah bocorkan kata sandi ke log
        """Representasi teks RconConfig dengan kata sandi disamarkan."""
        return (
            f"RconConfig(alamat={self.alamat!r}, port={self.port}, "
            f"kata_sandi='***', batas_waktu={self.batas_waktu})"
        )

    __str__ = __repr__


class ServerConfig(BaseModel):
    """Alamat Web UI/API (default hanya bisa diakses dari komputer sendiri)."""

    model_config = ConfigDict(extra="forbid")

    alamat: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_keys(cls, data):
        """Konversi kunci lama bahasa Inggris ke kunci bahasa Indonesia."""
        if isinstance(data, dict):
            return {_SERVER_KEY_MAP.get(k, k): v for k, v in data.items()}
        return data


class MoonAPIConfig(BaseModel):
    """Konfigurasi koneksi ke layanan MoonAPI (adapter eksternal)."""

    model_config = ConfigDict(extra="forbid")

    aktif: bool = False
    url_dasar: str = "http://127.0.0.1:8100"
    kunci_api: str = ""
    batas_waktu: float = Field(default=5.0, gt=0, le=120)
    percobaan_ulang: int = Field(default=2, ge=0, le=10)
    jeda_retry: float = Field(default=0.5, ge=0, le=60)
    jalur_health: str = ""
    jalur_event: str = ""

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_keys(cls, data):
        """Konversi kunci lama bahasa Inggris ke kunci bahasa Indonesia."""
        if isinstance(data, dict):
            return {_MOONAPI_KEY_MAP.get(k, k): v for k, v in data.items()}
        return data

    @field_validator("url_dasar")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        """Pastikan URL dasar kosong atau diawali http/https yang valid."""
        value = str(value or "").strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("url_dasar MoonAPI harus diawali http:// atau https://")
        return value

    @field_validator("jalur_health", "jalur_event")
    @classmethod
    def validate_path(cls, value: str) -> str:
        """Pastikan jalur opsional diawali '/' dan bebas dari '..'."""
        value = str(value or "").strip()
        if not value:
            return ""
        if not value.startswith("/") or ".." in value:
            raise ValueError("jalur MoonAPI harus diawali '/' dan tanpa '..'")
        return value

    def __repr__(self) -> str:  # jangan pernah bocorkan API key ke log
        """Representasi teks MoonAPIConfig dengan kunci API disamarkan."""
        return (
            f"MoonAPIConfig(aktif={self.aktif}, url_dasar={self.url_dasar!r}, "
            f"kunci_api='***', batas_waktu={self.batas_waktu}, "
            f"percobaan_ulang={self.percobaan_ulang}, jeda_retry={self.jeda_retry})"
        )

    __str__ = __repr__


class Settings(BaseModel):
    """Seluruh isi settings.json dengan penamaan bahasa Indonesia awam."""

    model_config = ConfigDict(extra="forbid")

    versi_skema: int = SCHEMA_VERSION
    username_tiktok: str = "your_username"
    ambil_katalog_gift: bool = True
    file_katalog_gift: str = "data/gift_id.json"
    file_backup_gift: str = "data/gift_id_backup.txt"
    file_aturan: str = "data/rules.json"
    folder_log: str = "data/logs"
    pemain_target: str = "@p"
    minimal_diamond: int = Field(default=0, ge=0)
    abaikan_bot: bool = True
    antrean_maksimal: int = Field(default=1000, ge=1)
    batas_perintah_per_detik: float = Field(default=10.0, gt=0)
    jeda_detik: int = Field(default=0, ge=0)
    aktifkan_livechat: bool = True
    kirim_chat_ke_minecraft: bool = False
    file_soundboard: str = "data/soundboard.json"
    folder_audio_soundboard: str = "data/soundboard"
    file_musik: str = "data/music.json"
    folder_audio_musik: str = "data/music"
    folder_web: str = "src/web"
    folder_backup_website: str = "data/backups/website"
    tema_dashboard: Literal["light", "dark"] = "light"
    minecraft_rcon: RconConfig = Field(default_factory=RconConfig)
    server_web: ServerConfig = Field(default_factory=ServerConfig)
    moonapi: MoonAPIConfig = Field(default_factory=MoonAPIConfig)

    @model_validator(mode="before")
    @classmethod
    def drop_obsolete_fields(cls, data):
        """Hapus field usang dan migrasikan kunci lama ke bahasa Indonesia."""
        if isinstance(data, dict):
            migrated: dict[str, Any] = {}
            for key, value in data.items():
                mapped = _SETTINGS_KEY_MAP.get(key, key)
                if mapped in _OBSOLETE_SETTINGS_KEYS or key in _OBSOLETE_SETTINGS_KEYS:
                    continue
                migrated[mapped] = value
            return migrated
        return data

    @field_validator("username_tiktok")
    @classmethod
    def clean_username(cls, value: str) -> str:
        """Bersihkan prefix '@' dan spasi pada username TikTok."""
        # Pengguna sering mengetik "@nama"; simpan tanpa @ dan tanpa spasi.
        value = value.strip().lstrip("@")
        if any(ch.isspace() for ch in value): raise ValueError("username_tiktok tidak boleh mengandung spasi")
        return value

    @field_validator("pemain_target")
    @classmethod
    def clean_target_player(cls, value: str) -> str:
        """Validasi dan rapikan nama atau selector pemain target."""
        value = value.strip()
        if not value or any(ch in value for ch in "\r\n\x00"): raise ValueError("pemain_target tidak valid")
        return value

    @field_validator("tema_dashboard", mode="before")
    @classmethod
    def normalize_theme(cls, value):
        """Normalisasi tema menjadi huruf kecil dan default 'light' bila kosong."""
        if value is None or str(value).strip() == "":
            return "light"
        return str(value).strip().lower()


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
        """Inisialisasi pengelola konfigurasi dengan path file dan lock thread."""
        # Urutan prioritas: argumen pemanggil -> env MOON_GIFT_SETTINGS -> default.
        env_path = os.environ.get("MOON_GIFT_SETTINGS")
        if config_path is None:
            config_path = env_path or (project_root() / "data" / "settings.json")
        self.file_path = Path(config_path)
        self._lock = threading.RLock()

    def load(self) -> Settings:
        """Baca file, merge default key yang belum ada, validasi, lalu sinkronkan."""
        with self._lock:
            try:
                raw = read_json(self.file_path)
            except Exception as e:  # noqa: BLE001 - error baca file/JSON dibungkus ConfigError
                raise ConfigError(f"Settings tidak bisa dibaca ({e})")

            if raw is None: raw = {}
            if not isinstance(raw, dict): raise ConfigError("settings.json harus berupa JSON")
            defaults = Settings().model_dump(mode="json")
            merged = _deep_merge(defaults, raw)
            try:
                settings = Settings.model_validate(merged)
            except ValidationError as exc: raise ConfigError("Settings tidak valid", detail=exc.errors())

            # Tulis ulang bila ada key yang ditambahkan/dimigrasikan/dihapus
            # agar data/settings.json selalu lengkap dan sinkron dengan schema.
            canonical = settings.model_dump(mode="json")
            if raw != canonical:
                self.save(settings)
            return settings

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
            current = self.load().model_dump(mode="json")
            try:
                settings = Settings.model_validate(_deep_merge(current, patch))
            # Validasi gagal = file lama tidak disentuh sama sekali.
            except ValidationError as exc: raise ConfigError("Settings tidak valid", detail=exc.errors())
            self.save(settings)
            return settings
