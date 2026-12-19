"""Titik rakit aplikasi (composition root).

``GiftService`` menyatukan semua komponen: config, log, katalog gift, rule,
RCON, dan engine. CLI, API, Web UI, serta desktop semuanya memakai service
yang sama sehingga perilakunya konsisten.
"""

from __future__ import annotations

import os
import threading
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from moon_gift.commands import validate_command
from moon_gift.config import ConfigManager, Settings, resolve_path
from moon_gift.engine import Engine, EventBus
from moon_gift.errors import CommandError, ConfigError
from moon_gift.gift_catalog import GiftCatalog
from moon_gift.livechat import LiveChatStore
from moon_gift.logging_setup import log_event, setup_logging
from moon_gift.media import music_audio_url, soundboard_audio_url
from moon_gift.music_changer import MusicChanger, MusicStore, MusicTrack
from moon_gift.plugin_hub import PluginHub
from moon_gift.plugin_maker import create_plugin
from moon_gift.plugin_market import PluginMarket
from moon_gift.rcon_client import RconClient
from moon_gift.rules import RuleEngine, RuleStore, TokenBucket
from moon_gift.soundboard import SoundboardStore, SoundEntry, file_play_event, play_entry
from moon_gift.website import WebsiteStore


class GiftService:
    """Objek utama aplikasi; dibuat sekali, lalu dipakai oleh semua antarmuka."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        dry_run: bool = False,
        client_factory=None,
    ):
        # 1) Konfigurasi dan log.
        self.config = ConfigManager(config_path)
        self.settings: Settings = self.config.load()
        self.logger = setup_logging(resolve_path(self.settings.log_dir))

        # 2) Komponen data: katalog gift dan aturan.
        self.catalog = GiftCatalog(self.settings)
        self.store = RuleStore(resolve_path(self.settings.rules_pathfile))
        self.rules = RuleEngine(
            self.store,
            target_player=self.settings.target_player,
            rate_limit_per_second=self.settings.rate_limit_per_second,
            default_cooldown=self.settings.cooldown_seconds,
        )

        # 3) Pengirim command ke Minecraft dan mesin TikTok Live.
        self.dry_run = dry_run
        self.rcon = RconClient.from_settings(self.settings, dry_run=dry_run, logger=self.logger)
        self.bus = EventBus()

        # 3b) Fitur tambahan: live chat, pengganti musik, soundboard, plugin.
        self.livechat = LiveChatStore()
        self.music_store = MusicStore(
            resolve_path(self.settings.music_pathfile),
            media_dir=resolve_path(self.settings.music_media_dir),
        )
        self.music = MusicChanger(self.rcon, store=self.music_store, bus=self.bus, logger=self.logger)
        self.soundboard = SoundboardStore(
            resolve_path(self.settings.soundboard_pathfile),
            media_dir=resolve_path(self.settings.soundboard_media_dir),
        )
        self.plugins = PluginHub(
            resolve_path(self.settings.plugins_dir),
            resolve_path(self.settings.plugin_state_pathfile),
            rcon=self.rcon,
            bus=self.bus,
            logger=self.logger,
            settings_provider=self.get_settings,
            target_player=self.settings.target_player,
        )
        self.plugin_market = PluginMarket(
            self.settings.plugin_hub_url, resolve_path(self.settings.plugins_dir)
        )
        self.website = WebsiteStore(resolve_path(self.settings.website_dir))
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
            plugins=self.plugins,
        )

        # 4) Riwayat event terbaru untuk endpoint /api/logs dan auth API.
        self.logs: deque[dict] = deque(maxlen=500)
        self.api_token: str | None = os.environ.get("MOON_GIFT_API_TOKEN") or None
        self.bus.subscribe(self._capture_log)
        self.plugins.load_all()

        # 5) Hook shutdown: entry point (web/desktop) mendaftarkan cara
        # menghentikan server di sini; fitur "Matikan program" memanggilnya.
        self._shutdown_hooks: list[Callable[[], None]] = []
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
    def status(self) -> dict:
        """Ringkasan kondisi aplikasi untuk dashboard/CLI."""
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
            },
            "settings_path": str(self.config.file_path),
            "rules_count": len(self.store.list()),
            "livechat_count": len(self.livechat),
            "music": self.music.current,
            "soundboard_count": len(self.soundboard.list()),
            "music_count": len(self.music_tracks()),
            "plugins": {
                "total": len(self.plugins.list_plugins()),
                "loaded": self.plugins.loaded_count(),
                "hub_url": self.settings.plugin_hub_url,
            },
        }

    @staticmethod
    def mask_settings(settings: Settings) -> dict:
        """Ubah settings menjadi dict dengan password RCON disamarkan."""
        data = settings.model_dump(mode="json")
        data["rcon"]["password"] = "***"
        return data

    def get_settings(self) -> dict:
        return self.mask_settings(self.settings)

    def update_settings(self, patch: dict) -> dict:
        """Simpan perubahan settings lalu samakan objek runtime dengan nilai baru."""
        if not isinstance(patch, dict):
            raise ConfigError("Update settings harus berupa object")

        # Jika Web UI mengirim kembali password "***", abaikan field itu supaya
        # password asli di file tidak ikut tertimpa.
        rcon_patch = patch.get("rcon")
        if isinstance(rcon_patch, dict) and rcon_patch.get("password") == "***":
            patch = {
                **patch,
                "rcon": {key: value for key, value in rcon_patch.items() if key != "password"},
            }

        old_plugin_paths = (self.settings.plugins_dir, self.settings.plugin_state_pathfile)
        old_music_paths = (self.settings.music_pathfile, self.settings.music_media_dir)
        old_sound_paths = (self.settings.soundboard_pathfile, self.settings.soundboard_media_dir)
        old_market = (self.settings.plugin_hub_url, self.settings.plugins_dir)
        old_website_dir = self.settings.website_dir
        settings = self.config.update(patch)
        self.settings = settings

        # Sinkronkan komponen yang menyimpan salinan nilai settings.
        self.catalog = GiftCatalog(settings)
        self.rules.target_player = settings.target_player
        self.rules.default_cooldown = settings.cooldown_seconds
        self.rules.rate_limiter = TokenBucket(
            settings.rate_limit_per_second, clock=self.rules.clock
        )
        self.engine.settings = settings
        self.engine.catalog = self.catalog
        self.plugins.target_player = settings.target_player
        if old_sound_paths != (settings.soundboard_pathfile, settings.soundboard_media_dir):
            self.soundboard = SoundboardStore(
                resolve_path(settings.soundboard_pathfile),
                media_dir=resolve_path(settings.soundboard_media_dir),
            )
            self.engine.soundboard = self.soundboard
        if old_music_paths != (settings.music_pathfile, settings.music_media_dir):
            self.music_store = MusicStore(
                resolve_path(settings.music_pathfile),
                media_dir=resolve_path(settings.music_media_dir),
            )
            self.music = MusicChanger(self.rcon, store=self.music_store, bus=self.bus, logger=self.logger)
        if old_plugin_paths != (settings.plugins_dir, settings.plugin_state_pathfile):
            self.plugins = PluginHub(
                resolve_path(settings.plugins_dir),
                resolve_path(settings.plugin_state_pathfile),
                rcon=self.rcon,
                bus=self.bus,
                logger=self.logger,
                settings_provider=self.get_settings,
                target_player=settings.target_player,
            )
            self.engine.plugins = self.plugins
            self.plugins.load_all()
        if old_market != (settings.plugin_hub_url, settings.plugins_dir):
            self.plugin_market = PluginMarket(settings.plugin_hub_url, resolve_path(settings.plugins_dir))
        if old_website_dir != settings.website_dir:
            self.website = WebsiteStore(resolve_path(settings.website_dir))

        # RCON cukup diperbarui di tempat agar koneksi lama tetap bisa dipakai.
        self.rcon.host = settings.rcon.host
        self.rcon.port = settings.rcon.port
        self.rcon.password = settings.rcon.password
        self.rcon.timeout = settings.rcon.timeout
        return self.get_settings()

    # --- operasi -----------------------------------------------------------
    async def refresh_gifts(self, username: str | None = None) -> dict:
        """Ambil ulang katalog gift dari TikTok Live."""
        # Import ditunda karena paket TikTokLive berat saat pertama dimuat.
        from TikTokLive import TikTokLiveClient

        username = (username or self.settings.tiktok_username or "").strip().lstrip("@")
        if not username:
            raise CommandError("Username TikTok belum diisi")
        client = TikTokLiveClient(unique_id=f"@{username}")
        return await self.catalog.refresh_gifts(client)

    async def start_engine(self, username: str | None = None) -> str:
        return await self.engine.start(username)

    async def stop_engine(self) -> str:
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

    # --- livechat / music / soundboard / plugin ----------------------------
    def livechat_list(self, limit: int = 100) -> list[dict]:
        return self.livechat.list(limit)

    def livechat_clear(self) -> None:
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
        """Bentuk trek untuk API/CLI; trek file mendapat ``audio_url``."""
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
        return self.music_store.audio_path(track_id)

    def music_update(self, track_id: str, patch: dict) -> dict:
        updated = self.music_store.update(track_id, patch)
        if not updated.enabled: self.music.forget(updated.id)
        return self._music_dto(updated)

    def music_delete(self, track_id: str) -> None:
        self.music.forget(str(track_id).strip().lower())
        self.music_store.delete(track_id)

    def music_toggle(self, track_id: str) -> dict:
        updated = self.music_store.toggle(track_id)
        if not updated.enabled: self.music.forget(updated.id)
        return self._music_dto(updated)

    def music_reset(self) -> list[dict]:
        """Kembalikan daftar trek ke bawaan (file unggahan lama ikut dihapus)."""
        if self.music.current: self.music.forget(self.music.current)
        return [self._music_dto(track) for track in self.music_store.reset()]

    def music_play(self, track: str, player: str = "@a") -> dict:
        return self.music.play(track, player)

    def music_stop(self, player: str = "@a") -> dict:
        return self.music.stop(player)

    # --- soundboard ---------------------------------------------------------
    def soundboard_list(self) -> list[dict]:
        return [self._sound_dto(entry) for entry in self.soundboard.list()]

    def soundboard_create_entry(self, entry: SoundEntry) -> dict:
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
        return self._sound_dto(self.soundboard.replace_audio(entry_id, filename, fileobj))

    def soundboard_update(self, entry_id: str, patch: dict) -> dict:
        return self._sound_dto(self.soundboard.update(entry_id, patch))

    def soundboard_delete(self, entry_id: str) -> None:
        self.soundboard.delete(entry_id)

    def soundboard_toggle(self, entry_id: str) -> dict:
        return self._sound_dto(self.soundboard.toggle(entry_id))

    def soundboard_audio_path(self, entry_id: str) -> Path:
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

    # --- plugin hub & maker -------------------------------------------------
    def plugin_create(self, name: str, description: str = "") -> dict:
        """Buat kerangka plugin baru lalu daftarkan ke Plugin Hub."""
        created = create_plugin(resolve_path(self.settings.plugins_dir), name, description)
        return {**created, "loaded": self.plugins.load(created["id"])["loaded"]}

    def plugin_enable(self, plugin_id: str) -> dict:
        return self.plugins.enable(plugin_id)

    def plugin_disable(self, plugin_id: str) -> dict:
        return self.plugins.disable(plugin_id)

    def plugin_reload(self, plugin_id: str) -> dict:
        return self.plugins.reload(plugin_id)

    def plugin_hub_catalog(self) -> list[dict]:
        """Ambil katalog plugin dari website statis Plugin Hub (localhost)."""
        local = {item["id"]: item for item in self.plugins.list_plugins()}
        items: list[dict] = []
        for entry in self.plugin_market.fetch_catalog():
            plugin_id = entry["id"]
            installed = plugin_id in local
            items.append({
                **entry,
                "installed": installed,
                "enabled": local[plugin_id]["enabled"] if installed else False,
                "loaded": local[plugin_id]["loaded"] if installed else False,
            })
        return items

    def plugin_hub_install(self, plugin_id: str, *, overwrite: bool = False) -> dict:
        """Unduh plugin dari website hub lalu pasang & muat di Plugin Hub lokal."""
        plugin_id = str(plugin_id or "").strip().lower()
        before = {item["id"]: item for item in self.plugins.list_plugins()}.get(plugin_id)
        downloaded = self.plugin_market.install(plugin_id, overwrite=overwrite)
        if before is not None and not before["enabled"]:
            info = self.plugins._info(plugin_id)  # state nonaktif dipertahankan
        elif before is not None and before["loaded"]:
            info = self.plugins.reload(plugin_id)
        else:
            info = self.plugins.load(plugin_id)
        return {**info, "source": downloaded.get("download_url"), "path": downloaded["path"]}

    def website_info(self) -> dict:
        """Status website kustom yang dilayani di ``/hub/``."""
        return self.website.info()

    def website_export_zip(self) -> bytes:
        """Buat ZIP website (index.html, style.css, logic.js, prompt.md)."""
        return self.website.export_zip()

    def website_import_zip(self, source) -> dict:
        """Ekstrak ZIP website unggahan pengguna ke folder website."""
        return self.website.import_zip(source)

    def website_file(self, rel_path: str = "") -> Path | None:
        """Path file website aman untuk disajikan di ``/hub/``."""
        return self.website.resolve_file(rel_path)

    def website_read_prompt(self) -> str:
        """Isi prompt.md untuk text box di Web UI."""
        return self.website.read_prompt()

    def website_write_prompt(self, content: str) -> str:
        """Simpan isi prompt.md dari text box di Web UI."""
        return self.website.write_prompt(content)

    def doctor(self) -> dict:
        """Pemeriksaan kesehatan: config, katalog, RCON, rule, engine, plugin."""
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
            "plugins": {
                "ok": True,
                "total": len(self.plugins.list_plugins()),
                "loaded": self.plugins.loaded_count(),
            },
        }
