"""Mesin utama: TikTok Live gift -> aturan -> command RCON.

Alurnya singkatnya:

    event gift TikTok
        -> handle_gift()  (buang bot / gift terlalu murah, masukkan ke antrian)
        -> _worker()      (ambil satu per satu dari antrian)
        -> process_event() (cocokkan rule, kirim command, catat hasil)
        -> EventBus       (kabari Web UI/WebSocket dan log)

Antrian penting supaya saat banyak gift datang bersamaan, command tetap
diproses berurutan dan aplikasi tidak macet.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from commands import validate_command
from config import Settings
from errors import EngineError
from gift_catalog import GiftCatalog
from livechat import LiveChatStore
from logging_setup import log_event
from models import CommandResult, GiftEvent, GiftProcessingResult
from rcon_client import RconClient
from rules import RuleEngine
from soundboard import file_play_event

STATUS_IDLE = "idle"
STATUS_CONNECTING = "connecting"
STATUS_LIVE = "live"
STATUS_ERROR = "error"


def _first_value(obj: Any, *names: str, default: Any = None) -> Any:
    """Ambil nilai pertama yang tidak None dari atribut/key ``names``.

    Event TikTokLive bisa berupa objek biasa atau dict, jadi helper ini
    menyembunyikan perbedaan keduanya.
    """
    for name in names:
        if isinstance(obj, dict):
            value = obj.get(name)
        else:
            value = getattr(obj, name, None)
        if value is not None: return value
    return default


class EventBus:
    """Papan pengumuman internal: satu event disiarkan ke semua pendengar."""

    def __init__(self):
        """Inisialisasi daftar pendengar, lock, dan buffer event terbaru."""
        self._subscribers: list[Callable[[dict], None]] = []
        self._lock = threading.Lock()
        self._recent: deque[dict] = deque(maxlen=200)

    def subscribe(self, callback: Callable[[dict], None]) -> Callable[[], None]:
        """Daftarkan pendengar; fungsi yang dikembalikan untuk berhenti mendengar."""
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            """Hapus callback ini dari daftar pendengar."""
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)
        return unsubscribe

    def publish(self, event_type: str, data: dict) -> None:
        """Umumkan event ke semua pendengar; satu pendengar error tidak mengganggu."""
        payload = {"type": event_type,"data": data,"timestamp": datetime.now(UTC).isoformat()}
        with self._lock:
            self._recent.append(payload)
            subscribers = list(self._subscribers)
        for callback in subscribers:
            with suppress(Exception): callback(payload)

    def recent(self) -> list[dict]:
        """Ambil salinan daftar event terbaru yang tersimpan."""
        with self._lock: return list(self._recent)


class Engine:
    """Mengatur koneksi TikTok Live dan memproses gift yang masuk."""

    def __init__(
        self,
        settings: Settings,
        rules: RuleEngine,
        rcon: RconClient,
        catalog: GiftCatalog | None = None,
        *,
        bus: EventBus | None = None,
        logger=None,
        client_factory: Callable[[str], Any] | None = None,
        livechat: LiveChatStore | None = None,
        soundboard=None,
    ):
        """Inisialisasi Engine dengan pengaturan, aturan, RCON, dan komponen pendukung."""
        self.settings = settings
        self.rules = rules
        self.rcon = rcon
        self.catalog = catalog
        self.bus = bus or EventBus()
        self.logger = logger
        # Komponen opsional supaya Engine tetap bisa dipakai sendirian di test.
        self.livechat = livechat if livechat is not None else LiveChatStore()
        self.soundboard = soundboard
        # client_factory bisa diganti di test agar tidak butuh TikTok asli.
        self.client_factory = client_factory

        self.status = STATUS_IDLE
        self.username: str | None = None
        self.last_error: str | None = None
        self.counters = {
            "gifts_received": 0,
            "commands_sent": 0,
            "commands_failed": 0,
            "commands_dropped": 0,
        }
        self._client: Any = None
        self._queue: asyncio.Queue[GiftEvent] | None = None
        self._worker_task: asyncio.Task | None = None
        self._client_task: asyncio.Task | None = None
        self._stopping = False

    # --- lifecycle ---------------------------------------------------------
    def _set_status(self, status: str, error: str | None = None) -> None:
        """Ubah status engine, umumkan ke UI, dan tulis ke log."""
        self.status = status
        self.last_error = error
        self.bus.publish("engine_status",{"status": status, "username": self.username, "error": error})
        if self.logger: log_event(self.logger, "engine status changed", status=status, error=error)

    def _ensure_queue(self) -> asyncio.Queue[GiftEvent]:
        """Buat antrian sekali saja; ukurannya dibatasi ``max_queue_size``."""
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self.settings.antrean_maksimal)
        return self._queue

    def _default_client_factory(self, username: str):
        """Buat instance ``TikTokLiveClient`` bawaan untuk username tertentu."""
        # Import ditunda agar modul ini tetap ringan saat tidak memakai TikTok.
        from TikTokLive import TikTokLiveClient
        return TikTokLiveClient(unique_id=f"@{username}")

    async def _close_client(self) -> None:
        """Putuskan koneksi client dengan aman (mendukung disconnect/close)."""
        client, self._client = self._client, None
        self._client_task = None
        if client is None:
            return
        with suppress(Exception):
            disconnect = getattr(client, "disconnect", None) or getattr(client, "close", None)
            if disconnect is not None:
                result = disconnect()
                if inspect.isawaitable(result):
                    await result

    async def _cancel_worker(self) -> None:
        """Hentikan tugas worker dan kosongkan antrian."""
        if self._worker_task is not None:
            self._worker_task.cancel()
            with suppress(asyncio.CancelledError, Exception): await self._worker_task
            self._worker_task = None
        self._queue = None

    async def _cleanup_after_client_end(self) -> None:
        """Bersihkan client dan worker setelah koneksi berakhir."""
        if self._stopping: return
        await self._close_client()
        await self._cancel_worker()

    def _on_client_task_done(self, task: asyncio.Task) -> None:
        """Dipanggil otomatis saat koneksi TikTok (task heartbeat) berakhir."""
        if self._stopping or self._client_task is not task: return
        self._client_task = None
        if task.cancelled(): return

        exc = task.exception()
        if exc is not None:
            self.last_error = str(exc)
            self._set_status(STATUS_ERROR, str(exc))
            if self.logger: log_event(self.logger, "client connection ended with error", level=40, error=str(exc))
        else:
            self._set_status(STATUS_IDLE)
        # Bersihkan antrian/worker di luar callback ini.
        with suppress(RuntimeError): asyncio.get_running_loop().create_task(self._cleanup_after_client_end())

    @staticmethod
    def _gift_event_type(client: Any) -> Any:
        """Kelas event gift yang sesuai untuk client.

        TikTokLive >= 7 mewajibkan kelas event (mis. TikTokLive.events.GiftEvent),
        bukan string "gift". Import TikTokLive ditunda agar client custom/fake
        tidak ikut menanggung import berat paket tersebut.
        """
        if getattr(client, "gift_event_type", None) is not None: return getattr(client, "gift_event_type", None)
        if any(cls.__module__.startswith("TikTokLive") for cls in type(client).__mro__):
            from TikTokLive.events import GiftEvent as TikTokLiveGiftEvent

            return TikTokLiveGiftEvent
        return "gift"

    @staticmethod
    def _comment_event_type(client: Any) -> Any:
        """Kelas event komentar TikTokLive; ``None`` jika client tidak mendukung."""
        explicit = getattr(client, "comment_event_type", None)
        if explicit is not None: return explicit
        if any(cls.__module__.startswith("TikTokLive") for cls in type(client).__mro__):
            from TikTokLive.events import CommentEvent

            return CommentEvent
        return None

    async def start(self, username: str | None = None) -> str:
        """Mulai mendengarkan TikTok Live tanpa memblokir event loop."""
        username = (username or self.settings.username_tiktok or "").strip().lstrip("@")
        if not username:
            raise EngineError("Username TikTok belum diisi")
        if self.status in (STATUS_CONNECTING, STATUS_LIVE):
            return self.status

        self.username = username
        self._set_status(STATUS_CONNECTING)
        factory = self.client_factory or self._default_client_factory
        try:
            # Siapkan antrian + worker sebelum connect agar event awal tidak hilang.
            queue = self._ensure_queue()
            if self._worker_task is None or self._worker_task.done(): self._worker_task = asyncio.create_task(self._worker(queue)) 
            client = factory(username)
            self._client = client

            # TikTokLive >= 7 mewajibkan kelas event, bukan string "gift".
            @client.on(self._gift_event_type(client))
            async def _on_gift(event):
                """Teruskan event gift ke ``handle_gift``."""
                await self.handle_gift(event)

            comment_type = self._comment_event_type(client)
            if comment_type is not None:
                @client.on(comment_type)
                async def _on_comment(event):
                    """Teruskan event komentar ke ``handle_comment``."""
                    await self.handle_comment(event)

            # client.connect() bersifat blocking sampai live berakhir.
            # Gunakan client.start() yang mengembalikan Task heartbeat.
            starter = getattr(client, "start", None)
            if callable(starter):
                result = starter()
                if inspect.isawaitable(result):
                    result = await result
                if isinstance(result, asyncio.Task):
                    self._client_task = result
                    self._client_task.add_done_callback(self._on_client_task_done)
            else:
                # Kompatibilitas dengan client lama/fake yang hanya punya connect().
                connected = client.connect()
                if inspect.isawaitable(connected): await connected

            self._set_status(STATUS_LIVE)
            if self.logger:log_event(self.logger, "engine started", username=username)
            return self.status
        except Exception as exc:
            # Kalau gagal di tengah jalan, jangan tinggalkan worker/client menggantung.
            await self._close_client()
            await self._cancel_worker()
            self.last_error = str(exc)
            self._set_status(STATUS_ERROR, str(exc))
            raise EngineError(f"Gagal memulai engine: {exc}") from exc

    async def stop(self) -> str:
        """Hentikan koneksi dan worker, lalu kembalikan status ke idle."""
        self._stopping = True
        try:
            await self._close_client()
            await self._cancel_worker()
            self.username = None
            self._set_status(STATUS_IDLE)
            return self.status
        finally: self._stopping = False

    # --- event handling ----------------------------------------------------
    @staticmethod
    def _extract_gift_event(raw: Any) -> GiftEvent | None:
        """Ubah event mentah TikTokLive (objek/dict) menjadi ``GiftEvent``."""
        if isinstance(raw, GiftEvent): return raw

        gift = _first_value(raw, "gift")
        user = _first_value(raw, "user")
        gift_name = _first_value(gift, "name", "gift_name") or _first_value(raw, "gift_name")
        gift_id = _first_value(gift, "id", "gift_id") or _first_value(raw, "gift_id")
        diamond = _first_value(gift, "diamond_count", "diamond", default=0) or 0
        repeat = _first_value(raw, "repeat_count", "count", default=1) or 1
        username = _first_value(user, "unique_id", "nickname", "id") or _first_value(raw, "username", default="unknown")
        is_bot = bool(_first_value(user, "is_bot", "is_fake", default=False))

        if not gift_name: return None
        try:
            return GiftEvent(
                gift_name=str(gift_name),
                gift_id=int(gift_id) if gift_id is not None else None,
                diamond_count=int(diamond),
                repeat_count=max(1, int(repeat)),
                username=str(username),
                is_bot=is_bot)

        except Exception:  # noqa: BLE001 - data event aneh dianggap tidak valid
            return None

    async def handle_gift(self, raw_event: Any) -> None:
        """Dipanggil handler TikTokLive: saring event lalu masukkan ke antrian."""
        event = self._extract_gift_event(raw_event)
        if event is None:return
        if self.settings.abaikan_bot and event.is_bot:return
        if event.diamond_count < self.settings.minimal_diamond:return

        queue = self._ensure_queue()
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # Antrian penuh: lebih baik event di-drop daripada memblokir TikTok.
            self.counters["commands_dropped"] += 1
            self.bus.publish("error",{"message": "Antrian penuh; gift event di-drop","event": event.model_dump(mode="json")})
            if self.logger: log_event(self.logger, "queue full, event dropped", level=40, gift=event.gift_name)

    @staticmethod
    def _extract_comment_event(raw: Any) -> tuple[str, str] | None:
        """Ambil ``(username, message)`` dari event komentar TikTokLive/dict."""
        user = _first_value(raw, "user")
        message = _first_value(raw, "comment", "message", "content")
        if message is None: return None
        username = _first_value(user, "unique_id", "nickname", "id") or _first_value(raw, "username", default="unknown")
        return str(username), str(message)

    async def handle_comment(self, raw_event: Any) -> dict | None:
        """Proses komentar live: simpan dan umumkan ke UI."""
        parsed = self._extract_comment_event(raw_event)
        if parsed is None or not self.settings.aktifkan_livechat: return None
        username, message = parsed
        entry = self.livechat.add(username, message)
        if entry is None: return None
        self.bus.publish("live_chat", entry)
        if self.logger: log_event(self.logger, "live chat", username=entry["username"], message=entry["message"])
        if self.settings.kirim_chat_ke_minecraft: await self._forward_chat(entry)
        return entry

    async def _forward_chat(self, entry: dict) -> None:
        """Kirim chat ke Minecraft lewat ``say`` (opsional, lihat settings)."""
        text = f"{entry['username']}: {entry['message']}"[:200]
        try: command = validate_command(f"say {text}")
        except Exception as exc:  # noqa: BLE001 - teks aneh cukup dilewati
            self.bus.publish("error", {"message": f"Chat tidak bisa dikirim: {exc}"})
            return
        started = time.perf_counter()
        try:
            response = await asyncio.to_thread(self.rcon.command, command)
            status = "dry_run" if self.rcon.dry_run else "success"
            self.counters["commands_sent"] += 1
            error = None
        except Exception as exc:  # noqa: BLE001 - kegagalan RCON dicatat
            response, status, error = None, "error", str(exc)
            self.counters["commands_failed"] += 1
        result = CommandResult(
            status=status,
            command=command,
            response=response if isinstance(response, str) else None,
            error=error,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
        self.bus.publish("command_result", result.model_dump(mode="json"))
        if self.logger:
            log_event(self.logger, "chat forwarded", username=entry["username"], status=status, command=command, error=error)

    async def _worker(self, queue: asyncio.Queue[GiftEvent]) -> None:
        """Loop latar belakang: ambil event dari antrian dan proses satu per satu."""
        while True:
            event = await queue.get()
            try:
                await self.process_event(event)
            except Exception as exc:  # noqa: BLE001 - worker tidak boleh mati
                if self.logger: log_event(self.logger, "worker error", level=40, error=str(exc))
            finally:
                queue.task_done()

    async def process_event(self, event: GiftEvent) -> GiftProcessingResult:
        """Cocokkan event dengan rule, jalankan command, dan catat hasilnya."""
        self.counters["gifts_received"] += 1
        self.bus.publish("gift_event", event.model_dump(mode="json"))
        if self.logger:
            log_event(
                self.logger,
                "gift received",
                gift=event.gift_name,
                gift_id=event.gift_id,
                diamond=event.diamond_count,
                count=event.repeat_count,
                username=event.username)

        try:
            commands = self.rules.match(event)
        except Exception as exc:  # noqa: BLE001 - error rule jangan mematikan worker
            result = GiftProcessingResult(
                event=event,
                results=[CommandResult(status="error", error=str(exc))],
                status="error")
            self._record(event, result)
            return result

        file_entries = []
        if self.soundboard is not None:
            # Soundboard yang terikat ke gift ini ikut dijalankan bersama rule.
            commands = [*commands, *self.soundboard.commands_for(event.gift_name, self.rules.target_player)]
            # Entri soundboard berupa file audio diputar di browser lewat event.
            file_entries = self.soundboard.files_for(event.gift_name)
        for entry in file_entries:
            data = file_play_event(entry, source="gift")
            data.update({"gift_name": event.gift_name, "username": event.username})
            if self.logger:
                log_event(
                    self.logger,
                    "soundboard file triggered",
                    name=entry.name,
                    file=entry.file,
                    gift=event.gift_name,
                )
            self.bus.publish("soundboard_played", data)

        if not commands and not file_entries:
            result = GiftProcessingResult(event=event, results=[CommandResult(status="no_rule")], status="no_rule")
            self._record(event, result)
            return result
            
        results: list[CommandResult] = []
        for command in commands:
            started = time.perf_counter()
            try:
                # RCON itu blocking; jalankan di thread agar event loop tetap responsif.
                response = await asyncio.to_thread(self.rcon.command, command)
                results.append(
                    CommandResult(
                        status="dry_run" if self.rcon.dry_run else "success",
                        command=command,
                        response=response if isinstance(response, str) else None,
                        duration_ms=(time.perf_counter() - started) * 1000))
                self.counters["commands_sent"] += 1

            except Exception as exc:  # noqa: BLE001 - gagal RCON/command diperlakukan sama
                results.append(
                    CommandResult(
                        status="error",
                        command=command,
                        error=str(exc),
                        duration_ms=(time.perf_counter() - started) * 1000))
                self.counters["commands_failed"] += 1

        for entry in file_entries:
            results.append(CommandResult(status="browser", command=f"audio {entry.name}"))
        status = results[0].status if results else "browser"
        result = GiftProcessingResult(event=event, results=results, status=status)
        self._record(event, result)
        return result

    def _record(self, event: GiftEvent, result: GiftProcessingResult) -> None:
        """Umumkan hasil command ke UI dan tulis ke log aplikasi + audit."""
        audit_logger = logging.getLogger("moon_gift.audit") if self.logger else None
        for item in result.results:
            self.bus.publish("command_result", item.model_dump(mode="json"))
            if self.logger:
                log_event(
                    self.logger,
                    "command result",
                    gift=event.gift_name,
                    username=event.username,
                    status=item.status,
                    command=item.command,
                    error=item.error,
                    duration_ms=round(item.duration_ms, 2))
            if audit_logger is not None:
                log_event(
                    audit_logger,
                    "audit",
                    username=event.username,
                    gift=event.gift_name,
                    command=item.command,
                    status=item.status)

    async def simulate(
        self,
        gift_name: str,
        *,
        quantity: int = 1,
        username: str = "simulator",
        diamond_count: int | None = None,
        gift_id: int | None = None,
    ) -> GiftProcessingResult:
        """Buat event gift palsu lalu proses seperti event asli."""
        if diamond_count is None and self.catalog is not None: diamond_count = self.catalog.diamond_count(gift_id=gift_id, gift_name=gift_name)
        return await self.process_event(GiftEvent(
        gift_name=gift_name,
        gift_id=gift_id,
        diamond_count=int(diamond_count or 0),
        repeat_count=max(1, int(quantity)),
        username=username))
