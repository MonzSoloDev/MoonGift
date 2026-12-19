"""REST API + WebSocket + Web UI Moon Gift (berbasis FastAPI).

Semua fitur yang ada di CLI juga tersedia lewat HTTP. Kalau environment
``MOON_GIFT_API_TOKEN`` diisi, endpoint di bawah ``/api``, ``/ready``,
``/readyz``, dan WebSocket wajib menyertakan token tersebut.
"""

from __future__ import annotations

import asyncio
import os
import signal
import threading
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from moon_gift.app import GiftService
from moon_gift.errors import MoonGiftError, NotFoundError, RuleError
from moon_gift.media import audio_media_type
from moon_gift.models import Rule
from moon_gift.soundboard import SoundEntry
from moon_gift.website import PLACEHOLDER_HTML

WEB_DIR = Path(__file__).parent / "web"


# --- Bentuk body request (divalidasi otomatis oleh FastAPI/Pydantic) -------
class EngineStartBody(BaseModel):
    username: str | None = None


class RconTestBody(BaseModel):
    command: str
    dry_run: bool | None = None


class SimulateBody(BaseModel):
    gift_name: str
    quantity: int = Field(default=1, ge=1)
    username: str = "simulator"
    diamond_count: int | None = Field(default=None, ge=0)
    gift_id: int | None = None


class RuleCreateBody(BaseModel):
    gift_name: str | None = None
    gift_id: int | None = None
    command: str
    multiplier: int = Field(default=1, ge=1)
    cooldown_seconds: int = Field(default=0, ge=0)
    enabled: bool = True
    min_quantity: int = Field(default=1, ge=1)


class ChatBody(BaseModel):
    username: str = "viewer"
    message: str = Field(min_length=1, max_length=300)


class MusicPlayBody(BaseModel):
    track: str
    player: str = "@a"


class MusicTrackCreateBody(BaseModel):
    id: str | None = None
    label: str
    sound: str
    description: str = ""
    enabled: bool = True


class MusicStopBody(BaseModel):
    player: str = "@a"


class SoundCreateBody(BaseModel):
    name: str
    sound: str
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    pitch: float = Field(default=1.0, ge=0.5, le=2.0)
    gift_name: str | None = None
    enabled: bool = True


class PluginCreateBody(BaseModel):
    name: str
    description: str = ""


class PluginHubInstallBody(BaseModel):
    overwrite: bool = False


class WebsitePromptBody(BaseModel):
    content: str


def _signal_shutdown() -> None:
    """Fallback terakhir: kirim SIGINT ke proses ini (ditangani uvicorn)."""
    with suppress(Exception):
        os.kill(os.getpid(), signal.SIGINT)


def _schedule_shutdown(service: GiftService) -> None:
    """Jalankan hook shutdown; bila tidak ada hook, fallback ke SIGINT."""
    if not service.request_shutdown():
        timer = threading.Timer(0.2, _signal_shutdown)
        timer.daemon = True
        timer.start()


def create_app(service: GiftService) -> FastAPI:
    """Rakit aplikasi FastAPI di sekitar ``GiftService`` yang sudah jadi."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Saat uvicorn berhenti (termasuk lewat /api/shutdown), bersihkan
        # koneksi yang masih hidup di event loop yang sama.
        yield
        with suppress(Exception):
            await service.stop_engine()
        with suppress(Exception):
            service.rcon.disconnect()

    app = FastAPI(title="Moon Gift", version="1.0.0", lifespan=lifespan)
    app.state.service = service

    # --- Autentikasi opsional ---------------------------------------------
    def require_token(
        x_api_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
        token: str | None = Query(default=None),
    ) -> None:
        """Cek token jika MOON_GIFT_API_TOKEN aktif.

        Token bisa dikirim lewat header ``X-API-Token``,
        ``Authorization: Bearer <token>``, atau query ``?token=`` (dipakai
        elemen ``<audio>`` yang tidak bisa mengatur header).
        """
        expected = service.api_token
        if not expected: return
        supplied = x_api_token or token
        if not supplied and authorization and authorization.lower().startswith("bearer "): supplied = authorization[7:]
        if supplied != expected:raise HTTPException(status_code=401, detail="Unauthorized")

    # Semua route yang memakai daftar ini otomatis wajib token (jika diset).
    protected = [Depends(require_token)]

    @app.exception_handler(MoonGiftError)
    async def moon_error_handler(_request: Request, exc: MoonGiftError):
        """Error aplikasi diubah menjadi JSON; NotFound -> HTTP 404, lainnya 400."""
        status = 404 if isinstance(exc, NotFoundError) else 400
        return JSONResponse(status_code=status, content={"error": exc.to_dict()})

    # --- Health check publik ----------------------------------------------
    @app.get("/health")
    @app.get("/healthz")
    async def health(): return {"status": "ok"}

    @app.get("/ready", dependencies=protected)
    @app.get("/readyz", dependencies=protected)
    async def ready():
        checks = service.doctor()
        ready_now = checks["config"]["ok"] and checks["gift_catalog"]["ok"]
        return {"ready": ready_now, "checks": checks}

    # --- Status & lifecycle engine ----------------------------------------
    @app.get("/api/status", dependencies=protected)
    async def status(): return service.status()

    @app.post("/api/engine/start", dependencies=protected)
    async def engine_start(body: EngineStartBody):
        try:
            state = await service.start_engine(body.username)
        except MoonGiftError as exc:
            raise HTTPException(status_code=503, detail=exc.to_dict())
        return {"status": state}

    @app.post("/api/engine/stop", dependencies=protected)
    async def engine_stop(): return {"status": await service.stop_engine()}

    @app.post("/api/shutdown", dependencies=protected)
    async def shutdown(background_tasks: BackgroundTasks):
        """Matikan program (engine, RCON, dan server Web/desktop).

        Shutdown dijadwalkan setelah respons terkirim supaya browser masih
        menerima jawaban ``shutting_down`` sebelum koneksi ditutup.
        """
        background_tasks.add_task(_schedule_shutdown, service)
        return {"status": "shutting_down"}

    # --- Settings ----------------------------------------------------------
    @app.get("/api/settings", dependencies=protected)
    async def get_settings(): return service.get_settings()

    @app.put("/api/settings", dependencies=protected)
    async def put_settings(patch: dict): return service.update_settings(patch)

    # --- Katalog gift ------------------------------------------------------
    @app.get("/api/gifts", dependencies=protected)
    async def gifts(search: str = "", limit: int = Query(default=50, ge=1, le=1000)):
        return {"items": service.catalog.search(search, limit), "total": len(service.catalog.load_gift_ids())}

    @app.post("/api/gifts/refresh", dependencies=protected)
    async def refresh_gifts(body: EngineStartBody | None = None):
        try:
            return await service.refresh_gifts(body.username if body else None)
        except Exception as exc:
            raise HTTPException(status_code=502,detail={"code": "refresh_failed", "message": str(exc)})

    # --- Rules -------------------------------------------------------------
    @app.get("/api/rules", dependencies=protected)
    async def list_rules():
        return [rule.model_dump(mode="json") for rule in service.store.list()]

    @app.post("/api/rules", dependencies=protected)
    async def create_rule(body: RuleCreateBody):
        try:
            rule = Rule(**body.model_dump())
            created = service.store.create(rule)
        except (RuleError, MoonGiftError) as exc: raise HTTPException(status_code=400, detail=exc.to_dict())
        except Exception as exc:  # validasi Pydantic
            raise HTTPException(status_code=400,detail={"code": "rule_error", "message": str(exc)})
        return created.model_dump(mode="json")

    @app.put("/api/rules/{rule_id}", dependencies=protected)
    async def update_rule(rule_id: str, patch: dict): return service.store.update(rule_id, patch).model_dump(mode="json")

    @app.delete("/api/rules/{rule_id}", dependencies=protected)
    async def delete_rule(rule_id: str):
        service.store.delete(rule_id)
        return {"deleted": rule_id}

    @app.post("/api/rules/{rule_id}/toggle", dependencies=protected)
    async def toggle_rule(rule_id: str): return service.store.toggle(rule_id).model_dump(mode="json")

    # --- RCON & simulator --------------------------------------------------
    @app.post("/api/rcon/test", dependencies=protected)
    async def rcon_test(body: RconTestBody):
        try:
            response = await asyncio.to_thread(service.rcon_test, body.command)
        except MoonGiftError as exc: raise HTTPException(status_code=400, detail=exc.to_dict())
        return {"response": response}

    @app.post("/api/simulate", dependencies=protected)
    async def simulate(body: SimulateBody):
        result = await service.simulate(
            body.gift_name,
            quantity=body.quantity,
            username=body.username,
            diamond_count=body.diamond_count,
            gift_id=body.gift_id,
        )
        return result.model_dump(mode="json")

    # --- Live chat ----------------------------------------------------------
    @app.get("/api/livechat", dependencies=protected)
    async def livechat(limit: int = Query(default=100, ge=1, le=500)):
        return {"items": service.livechat_list(limit)}

    @app.post("/api/livechat", dependencies=protected)
    async def simulate_chat(body: ChatBody):
        """Masukkan chat uji (atau chat manual) ke buffer live chat."""
        entry = await service.simulate_chat(body.username, body.message)
        return {"item": entry}

    @app.delete("/api/livechat", dependencies=protected)
    async def clear_livechat():
        service.livechat_clear()
        return {"cleared": True}

    # --- Music changer ------------------------------------------------------
    @app.get("/api/music/tracks", dependencies=protected)
    async def music_tracks():
        return {"items": service.music_tracks(), "current": service.music.current}

    @app.post("/api/music/tracks", dependencies=protected)
    async def music_track_create(body: MusicTrackCreateBody):
        return service.music_create(
            body.label,
            body.sound,
            description=body.description,
            track_id=body.id,
            enabled=body.enabled,
        )

    @app.post("/api/music/tracks/upload", dependencies=protected)
    async def music_track_upload(
        label: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
        description: Annotated[str, Form()] = "",
        id: Annotated[str | None, Form()] = None,
        enabled: Annotated[bool, Form()] = True,
    ):
        """Unggah file audio (mis. lagu.mp3) sebagai trek musik baru."""
        return service.music_create_file(
            label,
            file.filename or "audio",
            file.file,
            description=description,
            track_id=id,
            enabled=enabled,
        )

    @app.put("/api/music/tracks/{track_id}/audio", dependencies=protected)
    async def music_track_replace_audio(track_id: str, file: Annotated[UploadFile, File()]):
        """Ganti file audio sebuah trek dengan unggahan baru."""
        return service.music_replace_audio(track_id, file.filename or "audio", file.file)

    @app.get("/api/music/tracks/{track_id}/audio", dependencies=protected)
    async def music_track_audio(track_id: str):
        """Sajikan file audio trek agar bisa diputar di browser."""
        path = service.music_audio_path(track_id)
        return FileResponse(path, media_type=audio_media_type(path.name))

    @app.put("/api/music/tracks/{track_id}", dependencies=protected)
    async def music_track_update(track_id: str, patch: dict):
        return service.music_update(track_id, patch)

    @app.delete("/api/music/tracks/{track_id}", dependencies=protected)
    async def music_track_delete(track_id: str):
        service.music_delete(track_id)
        return {"deleted": track_id}

    @app.post("/api/music/tracks/{track_id}/toggle", dependencies=protected)
    async def music_track_toggle(track_id: str):
        return service.music_toggle(track_id)

    @app.post("/api/music/reset", dependencies=protected)
    async def music_reset():
        return {"items": service.music_reset(), "current": service.music.current}

    @app.post("/api/music/play", dependencies=protected)
    async def music_play(body: MusicPlayBody):
        result = await asyncio.to_thread(service.music_play, body.track, body.player)
        return result

    @app.post("/api/music/stop", dependencies=protected)
    async def music_stop(body: MusicStopBody | None = None):
        player = body.player if body else "@a"
        return await asyncio.to_thread(service.music_stop, player)

    # --- Soundboard ---------------------------------------------------------
    @app.get("/api/soundboard", dependencies=protected)
    async def soundboard_list():
        return service.soundboard_list()

    @app.post("/api/soundboard", dependencies=protected)
    async def soundboard_create(body: SoundCreateBody):
        try: entry = SoundEntry(**body.model_dump())
        except Exception as exc:
            raise HTTPException(status_code=400, detail={"code": "soundboard_error", "message": str(exc)})
        return service.soundboard_create_entry(entry)

    @app.post("/api/soundboard/upload", dependencies=protected)
    async def soundboard_upload(
        name: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
        volume: Annotated[float, Form()] = 1.0,
        pitch: Annotated[float, Form()] = 1.0,
        gift_name: Annotated[str | None, Form()] = None,
        enabled: Annotated[bool, Form()] = True,
    ):
        """Unggah file audio (mis. soundboard.mp3) sebagai entri soundboard."""
        return service.soundboard_create_file(
            name=name,
            filename=file.filename or "audio",
            fileobj=file.file,
            volume=volume,
            pitch=pitch,
            gift_name=gift_name,
            enabled=enabled,
        )

    @app.put("/api/soundboard/{entry_id}/audio", dependencies=protected)
    async def soundboard_replace_audio(entry_id: str, file: Annotated[UploadFile, File()]):
        """Ganti file audio entri soundboard dengan unggahan baru."""
        return service.soundboard_replace_audio(entry_id, file.filename or "audio", file.file)

    @app.get("/api/soundboard/{entry_id}/audio", dependencies=protected)
    async def soundboard_audio(entry_id: str):
        """Sajikan file audio soundboard agar bisa diputar di browser."""
        path = service.soundboard_audio_path(entry_id)
        return FileResponse(path, media_type=audio_media_type(path.name))

    @app.put("/api/soundboard/{entry_id}", dependencies=protected)
    async def soundboard_update(entry_id: str, patch: dict):
        return service.soundboard_update(entry_id, patch)

    @app.delete("/api/soundboard/{entry_id}", dependencies=protected)
    async def soundboard_delete(entry_id: str):
        service.soundboard_delete(entry_id)
        return {"deleted": entry_id}

    @app.post("/api/soundboard/{entry_id}/toggle", dependencies=protected)
    async def soundboard_toggle(entry_id: str):
        return service.soundboard_toggle(entry_id)

    @app.post("/api/soundboard/{entry_id}/tap", dependencies=protected)
    @app.post("/api/soundboard/{entry_id}/play", dependencies=protected)
    async def soundboard_play(entry_id: str):
        return await asyncio.to_thread(service.soundboard_play, entry_id)

    # --- Plugin hub & maker -------------------------------------------------
    @app.get("/api/plugins", dependencies=protected)
    async def plugins_list():
        return {"items": service.plugins.list_plugins(), "loaded": service.plugins.loaded_count()}

    @app.post("/api/plugins", dependencies=protected)
    async def plugins_create(body: PluginCreateBody):
        return await asyncio.to_thread(service.plugin_create, body.name, body.description)

    @app.post("/api/plugins/{plugin_id}/enable", dependencies=protected)
    async def plugins_enable(plugin_id: str):
        return await asyncio.to_thread(service.plugin_enable, plugin_id)

    @app.post("/api/plugins/{plugin_id}/disable", dependencies=protected)
    async def plugins_disable(plugin_id: str):
        return await asyncio.to_thread(service.plugin_disable, plugin_id)

    @app.post("/api/plugins/{plugin_id}/reload", dependencies=protected)
    async def plugins_reload(plugin_id: str):
        return await asyncio.to_thread(service.plugin_reload, plugin_id)

    # --- Plugin Hub (katalog & unduhan dari website statis localhost) ------
    @app.get("/api/plugin-hub", dependencies=protected)
    async def plugin_hub_catalog():
        try:
            items = await asyncio.to_thread(service.plugin_hub_catalog)
        except MoonGiftError as exc:
            return JSONResponse(
                status_code=502,
                content={"url": service.settings.plugin_hub_url, "items": [], "error": exc.to_dict()},
            )
        return {"url": service.settings.plugin_hub_url, "items": items}

    @app.post("/api/plugin-hub/{plugin_id}/install", dependencies=protected)
    async def plugin_hub_install(plugin_id: str, body: PluginHubInstallBody | None = None):
        overwrite = bool(body.overwrite) if body else False
        return await asyncio.to_thread(service.plugin_hub_install, plugin_id, overwrite=overwrite)

    # --- Log & pemain Minecraft -------------------------------------------
    @app.get("/api/logs", dependencies=protected)
    async def logs(limit: int = Query(default=100, ge=1, le=500)):
        return {"items": list(service.logs)[-limit:]}

    @app.get("/api/minecraft/players", dependencies=protected)
    async def players():
        try:
            response = await asyncio.to_thread(service.minecraft_players)
        except MoonGiftError as exc: raise HTTPException(status_code=502, detail=exc.to_dict())
        return {"response": response}

    # --- WebSocket realtime ------------------------------------------------
    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket, token: str | None = Query(default=None)):
        # Browser tidak bisa mengatur header pada WebSocket, jadi token lewat query.
        if service.api_token and token != service.api_token:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=200)

        def on_event(payload: dict) -> None:
            # EventBus bisa dipanggil dari thread lain; pindahkan ke event loop WS.
            def push() -> None:
                with suppress(asyncio.QueueFull): queue.put_nowait(payload)

            with suppress(RuntimeError):  # event loop sudah ditutup saat shutdown
                loop.call_soon_threadsafe(push)

        unsubscribe = service.bus.subscribe(on_event)
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    await websocket.send_json(payload)
                except TimeoutError:
                    # Kirim ping berkala agar koneksi tidak dianggap mati.
                    await websocket.send_json({"type": "ping"})
        except WebSocketDisconnect:
            pass
        finally:
            unsubscribe()

    # --- Website tampilan (/hub/) & ZIP -------------------------------------
    @app.get("/api/website", dependencies=protected)
    async def website_info(): return service.website_info()

    @app.get("/api/website/zip", dependencies=protected)
    async def website_zip():
        """Unduh ZIP website: index.html, style.css, logic.js, prompt.md."""
        data = await asyncio.to_thread(service.website_export_zip)
        return Response(
            content=data,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="moon-gift-website.zip"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/website/unzip", dependencies=protected)
    async def website_unzip(file: Annotated[UploadFile, File()]):
        """Ekstrak ZIP website unggahan pengguna ke ``website_dir``."""
        return await asyncio.to_thread(service.website_import_zip, file.file)

    @app.get("/api/website/prompt", dependencies=protected)
    async def website_prompt_get():
        """Ambil isi prompt.md untuk ditampilkan di text box."""
        return {"content": service.website_read_prompt()}

    @app.put("/api/website/prompt", dependencies=protected)
    async def website_prompt_put(body: WebsitePromptBody):
        """Simpan isi prompt.md dari text box Web UI."""
        content = await asyncio.to_thread(service.website_write_prompt, body.content)
        return {"content": content}

    @app.get("/hub")
    async def hub_redirect():
        return RedirectResponse(url="/hub/", status_code=307)

    @app.get("/hub/")
    async def hub_index():
        """Sajikan index.html website kustom, atau placeholder bila belum ada."""
        target = service.website_file("index.html")
        if target is None:
            return HTMLResponse(PLACEHOLDER_HTML)
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    @app.get("/hub/{asset_path:path}")
    async def hub_asset(asset_path: str):
        """Sajikan file statis website kustom (style.css, logic.js, dll)."""
        if not service.website.ready:
            raise HTTPException(status_code=404, detail="Not found")
        target = service.website_file(asset_path)
        if target is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    # --- File Web UI -------------------------------------------------------
    if WEB_DIR.exists(): app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    @app.get("/", response_class=HTMLResponse)
    async def index():
        index_file = WEB_DIR / "index.html"
        if not index_file.exists(): return HTMLResponse("<h1>Moon Gift UI belum tersedia</h1>")
        # Token disisipkan ke halaman supaya JS bisa memanggil API tanpa input manual.
        token = service.api_token or ""
        return HTMLResponse(index_file.read_text(encoding="UTF-8").replace("__GIFT_TOKEN_VALUE__", token))
    return app


def main() -> None:
    """Entry point ``moon-gift-api``: jalankan server Web/API dengan uvicorn."""
    import uvicorn

    service = GiftService()
    settings = service.settings
    host = os.environ.get("MOON_GIFT_HOST", settings.server.web_host)
    port = int(os.environ.get("MOON_GIFT_PORT", settings.server.web_port))
    config = uvicorn.Config(
        create_app(service),
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    # Endpoint /api/shutdown akan memanggil hook ini untuk menghentikan server.
    service.add_shutdown_hook(lambda: setattr(server, "should_exit", True))
    server.run()


if __name__ == "__main__":
    main()
