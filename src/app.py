"""Titik rakit aplikasi (composition root).

``GiftService`` menyatukan semua komponen: config, log, katalog gift, rule,
RCON, engine, website dashboard, dan adapter MoonAPI. Web UI/API memakai
service yang sama sehingga perilakunya konsisten.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from commands import validate_command
from config import ConfigManager, Settings, resolve_path
from engine import Engine, EventBus
from errors import CommandError, ConfigError
from gift_catalog import GiftCatalog
from livechat import LiveChatStore
from logging_setup import log_event, setup_logging
from media import music_audio_url, soundboard_audio_url
from music_changer import MusicChanger, MusicStore, MusicTrack
from rcon_client import RconClient
from rules import RuleEngine, RuleStore, TokenBucket
from services.moonapi_client import MoonAPIClient
from soundboard import (
    SoundboardStore,
    SoundEntry,
    file_play_event,
    play_entry,
)
from website import WebsiteStore


class GiftService:
    """Objek utama aplikasi; dibuat sekali, lalu dipakai oleh Web UI/API."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        dry_run: bool = False,
        client_factory=None,
    ):
        """Inisialisasi layanan utama aplikasi beserta seluruh komponennya."""
        # 1) Konfigurasi dan log.
        self.config = ConfigManager(config_path)
        self.settings: Settings = self.config.load()
        self.logger = setup_logging(resolve_path(self.settings.folder_log))

        # 2) Komponen data: katalog gift dan aturan.
        self.catalog = GiftCatalog(self.settings)
        self.store = RuleStore(resolve_path(self.settings.file_aturan))
        self.rules = RuleEngine(
            self.store,
            target_player=self.settings.pemain_target,
            rate_limit_per_second=self.settings.batas_perintah_per_detik,
            default_cooldown=self.settings.jeda_detik,
        )

        # 3) Pengirim command ke Minecraft dan mesin TikTok Live.
        self.dry_run = dry_run
        self.rcon = RconClient.from_settings(self.settings, dry_run=dry_run, logger=self.logger)
        self.bus = EventBus()

        # 3b) Fitur tambahan: live chat, pengganti musik, soundboard, website.
        self.livechat = LiveChatStore()
        self.music_store = MusicStore(
            resolve_path(self.settings.file_musik),
            media_dir=resolve_path(self.settings.folder_audio_musik),
        )
        self.music = MusicChanger(self.rcon, store=self.music_store, bus=self.bus, logger=self.logger)
        self.soundboard = SoundboardStore(
            resolve_path(self.settings.file_soundboard),
            media_dir=resolve_path(self.settings.folder_audio_soundboard),
        )
        self.website = WebsiteStore(
            resolve_path(self.settings.folder_web),
            backup_dir=resolve_path(self.settings.folder_backup_website),
        )
        self.moonapi = MoonAPIClient(self.settings.moonapi, logger=self.logger)
        self.engine = Engine(
            self.settings,
            self.rules,
            self.rcon,
            self.catalog,
            bus=self.bus,
            logger=self.logger,
            client_factory=client_factory,
            livechat=self.livechat,
            soundboard=self.soundboard,
        )

        # 4) Riwayat event terbaru untuk endpoint resource logs dan auth API.
        self.logs: deque[dict] = deque(maxlen=500)
        self.api_token: str | None = os.environ.get("MOON_GIFT_API_TOKEN") or None
        self.bus.subscribe(self._capture_log)

        # 5) Hook shutdown: entry point web mendaftarkan cara menghentikan
        # server di sini; aksi "shutdown" memanggilnya.
        self._shutdown_hooks: list[Callable[[], None]] = []
        self._rcon_ping_cache: tuple[float, bool] | None = None
        self._shutdown_lock = threading.Lock()
        self._shutdown_requested = False

    def add_shutdown_hook(self, hook: Callable[[], None]) -> None:
        """Daftarkan fungsi yang dijalankan saat program diminta berhenti.

        Jika shutdown sudah diminta lebih dulu, hook langsung dijalankan agar
        entry point yang mendaftar terlambat tetap ikut berhenti.
        """
        with self._shutdown_lock:
            self._shutdown_hooks.append(hook)
            already_requested = self._shutdown_requested
        if already_requested:
            with suppress(Exception):
                hook()

    def request_shutdown(self) -> bool:
        """Jalankan semua hook shutdown sekali saja (aman dipanggil berulang).

        Mengembalikan ``True`` bila ada minimal satu hook terdaftar; ``False``
        berarti server dirakit tanpa hook sehingga pemanggil perlu fallback.
        """
        with self._shutdown_lock:
            hooks = list(self._shutdown_hooks)
            if self._shutdown_requested:
                return bool(hooks)
            self._shutdown_requested = True
        for hook in hooks:
            # Satu hook gagal tidak boleh menghalangi hook/penutupan lain.
            with suppress(Exception):
                hook()
        return bool(hooks)

    @property
    def shutdown_requested(self) -> bool:
        """True setelah ada permintaan shutdown (dipakai test/status)."""
        return self._shutdown_requested

    def _capture_log(self, payload: dict) -> None:
        """Simpan event dari EventBus ke riwayat di memori."""
        self.logs.append(payload)

    # --- status & settings -------------------------------------------------
    def _cached_rcon_ping(self, ttl: float = 2.0) -> bool:
        """Cek status RCON dengan cache singkat agar polling dashboard tetap cepat."""
        if self.dry_run:
            return False
        now = time.monotonic()
        if self._rcon_ping_cache is not None and (now - self._rcon_ping_cache[0]) < ttl:
            return self._rcon_ping_cache[1]
        ok = self.rcon.ping()
        self._rcon_ping_cache = (now, ok)
        return ok

    def status(self) -> dict:
        """Ringkasan kondisi aplikasi untuk dashboard."""
        return {
            "engine": {
                "status": self.engine.status,
                "username": self.engine.username,
                "last_error": self.engine.last_error,
                "counters": dict(self.engine.counters),
            },
            "rcon": {
                "host": self.rcon.host,
                "port": self.rcon.port,
                "dry_run": self.dry_run,
                "connected": self._cached_rcon_ping(),
            },
            "settings_path": str(self.config.file_path),
            "rules_count": len(self.store.list()),
            "livechat_count": len(self.livechat),
            "music": self.music.current,
            "soundboard_count": len(self.soundboard.list()),
            "music_count": len(self.music_tracks()),
            "moonapi": self.moonapi.status(),
            "ready": self.catalog.gift_ids_path.exists(),
            "theme": self.settings.tema_dashboard,
        }

    @staticmethod
    def mask_settings(settings: Settings) -> dict:
        """Ubah settings menjadi dict dengan sandi RCON & kunci MoonAPI disamarkan."""
        data = settings.model_dump(mode="json")
        data["minecraft_rcon"]["kata_sandi"] = "***"
        data["moonapi"]["kunci_api"] = "***"
        return data

    def get_settings(self) -> dict:
        """Ambil konfigurasi saat ini dengan secret disamarkan."""
        return self.mask_settings(self.settings)

    @staticmethod
    def _strip_masked_secrets(patch: dict) -> dict:
        """Buang field secret yang dikirim balik dalam bentuk '***'."""
        patch = dict(patch)
        for container_key, secret_keys in (
            ("minecraft_rcon", ("kata_sandi", "password")),
            ("rcon", ("kata_sandi", "password")),
            ("moonapi", ("kunci_api", "api_key")),
        ):
            nested = patch.get(container_key)
            if isinstance(nested, dict):
                cleaned = dict(nested)
                for key in secret_keys:
                    if cleaned.get(key) == "***":
                        cleaned.pop(key, None)
                patch[container_key] = cleaned
        return patch

    def update_settings(self, patch: dict) -> dict:
        """Simpan perubahan settings lalu samakan objek runtime dengan nilai baru."""
        if not isinstance(patch, dict):
            raise ConfigError("Update settings harus berupa object")

        patch = self._strip_masked_secrets(patch)

        old_music_paths = (self.settings.file_musik, self.settings.folder_audio_musik)
        old_sound_paths = (self.settings.file_soundboard, self.settings.folder_audio_soundboard)
        old_website = (self.settings.folder_web, self.settings.folder_backup_website)
        settings = self.config.update(patch)
        self.settings = settings

        # Sinkronkan komponen yang menyimpan salinan nilai settings.
        self.catalog = GiftCatalog(settings)
        self.rules.target_player = settings.pemain_target
        self.rules.default_cooldown = settings.jeda_detik
        self.rules.rate_limiter = TokenBucket(
            settings.batas_perintah_per_detik, clock=self.rules.clock
        )
        self.engine.settings = settings
        self.engine.catalog = self.catalog
        if old_sound_paths != (settings.file_soundboard, settings.folder_audio_soundboard):
            self.soundboard = SoundboardStore(
                resolve_path(settings.file_soundboard),
                media_dir=resolve_path(settings.folder_audio_soundboard),
            )
            self.engine.soundboard = self.soundboard
        if old_music_paths != (settings.file_musik, settings.folder_audio_musik):
            self.music_store = MusicStore(
                resolve_path(settings.file_musik),
                media_dir=resolve_path(settings.folder_audio_musik),
            )
            self.music = MusicChanger(self.rcon, store=self.music_store, bus=self.bus, logger=self.logger)
        if old_website != (settings.folder_web, settings.folder_backup_website):
            self.website = WebsiteStore(
                resolve_path(settings.folder_web),
                backup_dir=resolve_path(settings.folder_backup_website),
            )

        # RCON cukup diperbarui di tempat agar koneksi lama tetap bisa dipakai.
        self.rcon.host = settings.minecraft_rcon.alamat
        self.rcon.port = settings.minecraft_rcon.port
        self.rcon.password = settings.minecraft_rcon.kata_sandi
        self.rcon.timeout = settings.minecraft_rcon.batas_waktu
        self.moonapi.update_config(settings.moonapi)
        return self.get_settings()

    # --- operasi -----------------------------------------------------------
    async def refresh_gifts(self, username: str | None = None) -> dict:
        """Ambil ulang katalog gift dari TikTok Live."""
        # Import ditunda karena paket TikTokLive berat saat pertama dimuat.
        from TikTokLive import TikTokLiveClient

        username = (username or self.settings.username_tiktok or "").strip().lstrip("@")
        if not username:
            raise CommandError("Username TikTok belum diisi")
        client = TikTokLiveClient(unique_id=f"@{username}")
        return await self.catalog.refresh_gifts(client)

    async def start_engine(self, username: str | None = None) -> str:
        """Mulai engine TikTok Live untuk username yang diberikan."""
        return await self.engine.start(username)

    async def stop_engine(self) -> str:
        """Hentikan engine TikTok Live yang sedang berjalan."""
        return await self.engine.stop()

    def rcon_test(self, command: str) -> str:
        """Validasi command lalu kirim langsung ke RCON (untuk tombol tes)."""
        command = validate_command(command)
        return self.rcon.command(command)

    def minecraft_players(self) -> str:
        """Minta daftar pemain online lewat command RCON ``list``."""
        return self.rcon.command("list")

    async def simulate(self, gift_name: str, **kwargs):
        """Proses gift palsu tanpa TikTok Live (untuk latihan/testing)."""
        return await self.engine.simulate(gift_name, **kwargs)

    # --- livechat / music / soundboard -------------------------------------
    def livechat_list(self, limit: int = 100) -> list[dict]:
        """Ambil daftar pesan livechat terbaru sesuai batas jumlah."""
        return self.livechat.list(limit)

    def livechat_clear(self) -> None:
        """Hapus seluruh riwayat pesan livechat."""
        self.livechat.clear()

    async def simulate_chat(self, username: str, message: str) -> dict:
        """Masukkan chat palsu lewat pipeline yang sama dengan chat TikTok."""
        entry = await self.engine.handle_comment(
            {"user": {"unique_id": username}, "comment": message}
        )
        if entry is None: raise CommandError("Pesan chat kosong atau livechat dinonaktifkan")
        return entry

    @staticmethod
    def _music_dto(track: MusicTrack) -> dict:
        """Bentuk trek untuk API; trek file mendapat ``audio_url``."""
        data = track.model_dump(mode="json")
        if track.file: data["audio_url"] = music_audio_url(track.id)
        return data

    @staticmethod
    def _sound_dto(entry: SoundEntry) -> dict:
        """Bentuk entri soundboard; entri file mendapat ``audio_url``."""
        data = entry.model_dump(mode="json")
        if entry.file: data["audio_url"] = soundboard_audio_url(entry.id)
        return data

    def music_tracks(self) -> list[dict]:
        """Kembalikan daftar seluruh trek musik dalam bentuk dict."""
        return [self._music_dto(track) for track in self.music_store.list()]

    def music_create(
        self,
        label: str,
        sound: str,
        description: str = "",
        track_id: str | None = None,
        enabled: bool = True,
    ) -> dict:
        """Tambah trek musik berbasis sound Minecraft (id otomatis dari label)."""
        track = self.music_store.create(
            label=label, sound=sound, description=description, track_id=track_id, enabled=enabled
        )
        return self._music_dto(track)

    def music_create_file(
        self,
        label: str,
        filename: str,
        fileobj,
        description: str = "",
        track_id: str | None = None,
        enabled: bool = True,
    ) -> dict:
        """Tambah trek musik dari file audio unggahan pengguna (.mp3, .wav, ...)."""
        track = self.music_store.create(
            label=label,
            description=description,
            track_id=track_id,
            enabled=enabled,
            audio=(filename, fileobj),
        )
        return self._music_dto(track)

    def music_replace_audio(self, track_id: str, filename: str, fileobj) -> dict:
        """Ganti file audio trek; trek otomatis menjadi tipe file."""
        updated = self.music_store.replace_audio(track_id, filename, fileobj)
        if not updated.enabled: self.music.forget(updated.id)
        return self._music_dto(updated)

    def music_audio_path(self, track_id: str) -> Path:
        """Ambil path file audio untuk trek musik tertentu."""
        return self.music_store.audio_path(track_id)

    def music_update(self, track_id: str, patch: dict) -> dict:
        """Perbarui metadata trek musik dan sinkronkan status pemutarannya."""
        updated = self.music_store.update(track_id, patch)
        if not updated.enabled: self.music.forget(updated.id)
        return self._music_dto(updated)

    def music_delete(self, track_id: str) -> None:
        """Hapus trek musik dari daftar dan memori pemutar."""
        self.music.forget(str(track_id).strip().lower())
        self.music_store.delete(track_id)

    def music_toggle(self, track_id: str) -> dict:
        """Ubah status aktif/nonaktif trek musik."""
        updated = self.music_store.toggle(track_id)
        if not updated.enabled: self.music.forget(updated.id)
        return self._music_dto(updated)

    def music_reset(self) -> list[dict]:
        """Kembalikan daftar trek ke bawaan (file unggahan lama ikut dihapus)."""
        if self.music.current: self.music.forget(self.music.current)
        return [self._music_dto(track) for track in self.music_store.reset()]

    def music_play(self, track: str, player: str = "@a") -> dict:
        """Putar trek musik untuk pemain target melalui RCON."""
        return self.music.play(track, player)

    def music_stop(self, player: str = "@a") -> dict:
        """Hentikan pemutaran musik untuk pemain target."""
        return self.music.stop(player)

    # --- soundboard ---------------------------------------------------------
    def soundboard_list(self) -> list[dict]:
        """Kembalikan daftar seluruh tombol soundboard dalam bentuk dict."""
        return [self._sound_dto(entry) for entry in self.soundboard.list()]

    def soundboard_create_entry(self, entry: SoundEntry) -> dict:
        """Tambahkan entri soundboard baru berbasis sound Minecraft."""
        return self._sound_dto(self.soundboard.create(entry))

    def soundboard_create_file(
        self,
        name: str,
        filename: str,
        fileobj,
        *,
        volume: float = 1.0,
        pitch: float = 1.0,
        gift_name: str | None = None,
        enabled: bool = True,
    ) -> dict:
        """Tambah tombol soundboard dari file audio unggahan pengguna."""
        entry = self.soundboard.create_file(
            name=name,
            filename=filename,
            fileobj=fileobj,
            volume=volume,
            pitch=pitch,
            gift_name=gift_name,
            enabled=enabled,
        )
        return self._sound_dto(entry)

    def soundboard_replace_audio(self, entry_id: str, filename: str, fileobj) -> dict:
        """Ganti file audio pada entri soundboard yang sudah ada."""
        return self._sound_dto(self.soundboard.replace_audio(entry_id, filename, fileobj))

    def soundboard_update(self, entry_id: str, patch: dict) -> dict:
        """Perbarui konfigurasi entri soundboard."""
        return self._sound_dto(self.soundboard.update(entry_id, patch))

    def soundboard_delete(self, entry_id: str) -> None:
        """Hapus entri soundboard beserta file audionya jika ada."""
        self.soundboard.delete(entry_id)

    def soundboard_toggle(self, entry_id: str) -> dict:
        """Ubah status aktif/nonaktif entri soundboard."""
        return self._sound_dto(self.soundboard.toggle(entry_id))

    def soundboard_audio_path(self, entry_id: str) -> Path:
        """Ambil path file audio untuk entri soundboard tertentu."""
        return self.soundboard.audio_path(entry_id)

    def soundboard_play(self, entry_id: str) -> dict:
        """Putar satu tombol soundboard: sound lewat RCON, file lewat browser."""
        entry = self.soundboard.get(entry_id)
        if entry.file:
            data = file_play_event(entry, source="manual")
            if self.logger:
                log_event(self.logger, "soundboard file played", name=entry.name, file=entry.file)
            self.bus.publish("soundboard_played", data)
            return data
        return play_entry(self.rcon, entry, player=self.rules.target_player, logger=self.logger)

    # --- website dashboard / zip-unzip -------------------------------------
    def website_info(self) -> dict:
        """Status website kustom yang dilayani di ``/`` (alias ``/hub/``)."""
        return self.website.info()

    def website_export_zip(self, dashboard_id: str | None = None) -> bytes:
        """Buat ZIP dashboard aktif, atau dashboard lama bila ``dashboard_id`` diisi."""
        return self.website.export_zip(dashboard_id)

    def website_import_zip(self, source, name: str | None = None) -> dict:
        """Backup lalu ekstrak ZIP unggahan pengguna sebagai dashboard aktif."""
        return self.website.import_zip(source, name=name)

    def website_rename_dashboard(self, dashboard_id: str, name: str) -> dict:
        """Beri nama kustom untuk dashboard aktif atau salah satu dashboard lama."""
        return self.website.rename_dashboard(dashboard_id, name)

    def website_activate_dashboard(self, dashboard_id: str) -> dict:
        """Aktifkan kembali dashboard lama; dashboard yang tergantikan masuk riwayat."""
        return self.website.activate_dashboard(dashboard_id)

    def website_set_primary_dashboard(self, dashboard_id: str) -> dict:
        """Tetapkan dashboard pilihan sebagai primary yang tampil di ``/``."""
        return self.website.set_primary_dashboard(dashboard_id)

    def website_delete_dashboard(self, dashboard_id: str) -> dict:
        """Hapus satu dashboard lama dari daftar riwayat dashboard."""
        return self.website.delete_dashboard(dashboard_id)

    def website_file(self, rel_path: str = "") -> Path | None:
        """Path file website aman untuk disajikan di ``/`` dan ``/hub/``."""
        return self.website.resolve_file(rel_path)

    def website_read_prompt(self) -> str:
        """Isi prompt.md untuk text box di Web UI."""
        return self.website.read_prompt()

    def website_write_prompt(self, content: str) -> str:
        """Simpan isi prompt.md dari text box di Web UI."""
        return self.website.write_prompt(content)

    # --- MoonAPI adapter ----------------------------------------------------
    def moonapi_health(self, path: str | None = None) -> dict:
        """Cek kesehatan MoonAPI (mock fallback saat nonaktif)."""
        return self.moonapi.health_check(path)

    def moonapi_request(self, method: str, path: str, **kwargs) -> dict:
        """Kirim request generik ke MoonAPI sesuai path dari pemanggil."""
        return self.moonapi.request(method, path, **kwargs)

    def moonapi_send(self, event_type: str, data: dict | None = None) -> dict:
        """Kirim event/data ke MoonAPI (mock fallback saat nonaktif)."""
        return self.moonapi.send_event(event_type, data)

    def doctor(self) -> dict:
        """Pemeriksaan kesehatan: config, katalog, RCON, rule, engine, MoonAPI."""
        return {
            "config": {"ok": True, "path": str(self.config.file_path)},
            "gift_catalog": {
                "ok": self.catalog.gift_ids_path.exists(),
                "path": str(self.catalog.gift_ids_path),
                "count": len(self.catalog.load_gift_ids()),
            },
            "rcon": {"ok": self.rcon.ping(), "host": self.rcon.host, "port": self.rcon.port},
            "rules": {"ok": True, "count": len(self.store.list())},
            "engine": {"ok": self.engine.status != "error", "status": self.engine.status},
            "moonapi": {"ok": True, **self.moonapi.status()},
        }
