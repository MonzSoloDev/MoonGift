"""REST API + WebSocket + Web UI Moon Gift (berbasis FastAPI).

Endpoint API sengaja dipadatkan menjadi 10 endpoint final:

1. ``GET  /api/health``                  health check publik
2. ``GET  /api/status``                  status layanan + engine + MoonAPI
3. ``GET  /api/settings``                baca settings (secret disamarkan)
4. ``PUT  /api/settings``                ubah settings (atomic + validasi)
5. ``GET  /api/resources/{resource}``    baca resource (rules, gifts, music, ...)
6. ``POST /api/actions/{action}``        semua aksi/CRUD aplikasi
7. ``GET  /api/website/zip``             unduh ZIP dashboard aktif
8. ``POST /api/website/unzip``           unggah/import ZIP dashboard (backup dulu)
9. ``POST /api/moonapi/{action}``        adapter MoonAPI (health/request/send)
10. ``WS  /ws/events``                   event realtime (WebSocket)

Kalau ``MOON_GIFT_API_TOKEN`` diisi, seluruh endpoint ``/api/*`` (kecuali
``/api/health``) dan WebSocket wajib menyertakan token tersebut.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import threading
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from app import GiftService
from errors import MoonGiftError, NotFoundError, RuleError
from media import audio_media_type
from models import Rule
from soundboard import SoundEntry

WEB_DIR = Path(__file__).parent / "web"
PANEL_DIR = Path(__file__).parent / "panel"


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


async def _read_payload(request: Request) -> tuple[dict, dict]:
    """Baca body JSON atau form/multipart menjadi ``(data, files)``."""
    content_type = request.headers.get("content-type", "").lower()
    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        data: dict = {}
        files: dict = {}
        for key, value in form.multi_items():
            if hasattr(value, "file") and hasattr(value, "filename"):
                files[key] = value
            else:
                data[key] = value
        return data, files
    raw = await request.body()
    if not raw:
        return {}, {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_json", "message": "Body request harus JSON yang valid"},
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_body", "message": "Body request harus berupa object"},
        )
    return data, {}


def _as_bool(value, default: bool = True) -> bool:
    """Konversi nilai form/JSON menjadi boolean dengan aman."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "ya"}


def _as_float(value, default: float) -> float:
    """Konversi nilai menjadi float; kembalikan default bila kosong/tidak valid."""
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _as_int(value, default: int) -> int:
    """Konversi nilai menjadi int; kembalikan default bila kosong/tidak valid."""
    try:
        return int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _patch_from(data: dict, *, exclude: tuple[str, ...] = ("id", "patch")) -> dict:
    """Ambil patch dari field ``patch`` atau dari sisa field body selain exclude."""
    nested = data.get("patch")
    if isinstance(nested, dict):
        return nested
    return {key: value for key, value in data.items() if key not in exclude}


def create_app(service: GiftService) -> FastAPI:
    """Rakit aplikasi FastAPI di sekitar ``GiftService`` yang sudah jadi."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """Kelola siklus hidup aplikasi dan bersihkan koneksi saat shutdown."""
        yield
        with suppress(Exception):
            await service.stop_engine()
        with suppress(Exception):
            service.rcon.disconnect()

    app = FastAPI(title="Moon Gift", version="2.0.0", lifespan=lifespan)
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
        if supplied != expected: raise HTTPException(status_code=401, detail="Unauthorized")

    protected = [Depends(require_token)]

    @app.exception_handler(MoonGiftError)
    async def moon_error_handler(_request: Request, exc: MoonGiftError):
        """Error aplikasi diubah menjadi JSON; NotFound -> HTTP 404, lainnya 400."""
        status = 404 if isinstance(exc, NotFoundError) else 400
        return JSONResponse(status_code=status, content={"error": exc.to_dict()})

    # --- 1. Health check ---------------------------------------------------
    @app.get("/api/health")
    async def health():
        """Periksa status kesehatan dasar server API (publik)."""
        return {"status": "ok"}

    # --- 2. Status ---------------------------------------------------------
    @app.get("/api/status", dependencies=protected)
    async def status():
        """Ambil status terkini layanan, engine, RCON, dan MoonAPI."""
        return service.status()

    # --- 3 & 4. Settings ---------------------------------------------------
    @app.get("/api/settings", dependencies=protected)
    async def get_settings():
        """Ambil konfigurasi aplikasi saat ini (secret disamarkan)."""
        return service.get_settings()

    @app.put("/api/settings", dependencies=protected)
    async def put_settings(patch: dict):
        """Perbarui konfigurasi aplikasi dan sinkronkan ke semua komponen."""
        return service.update_settings(patch)

    # --- 5. Resource reads -------------------------------------------------
    @app.get("/api/resources/{resource}", dependencies=protected)
    async def get_resource(resource: str, request: Request):
        """Baca resource aplikasi: rules, gifts, livechat, music, soundboard, website, logs, players, audio."""
        query = request.query_params

        if resource == "rules":
            return [rule.model_dump(mode="json") for rule in service.store.list()]

        if resource == "gifts":
            search = query.get("search", "")
            limit = max(1, min(1000, _as_int(query.get("limit"), 50)))
            return {"items": service.catalog.search(search, limit), "total": len(service.catalog.load_gift_ids())}

        if resource == "livechat":
            limit = max(1, min(500, _as_int(query.get("limit"), 100)))
            return {"items": service.livechat_list(limit)}

        if resource == "music":
            return {"items": service.music_tracks(), "current": service.music.current}

        if resource == "soundboard":
            return service.soundboard_list()

        if resource == "website":
            return {**service.website_info(), "prompt": service.website_read_prompt()}

        if resource == "website_prompt":
            return {"content": service.website_read_prompt()}

        if resource == "logs":
            limit = max(1, min(500, _as_int(query.get("limit"), 100)))
            return {"items": list(service.logs)[-limit:]}

        if resource == "players":
            try:
                response = await asyncio.to_thread(service.minecraft_players)
            except MoonGiftError as exc:
                raise HTTPException(status_code=502, detail=exc.to_dict())
            return {"response": response}

        if resource == "music_audio":
            track_id = query.get("id", "")
            if not track_id:
                raise HTTPException(status_code=400, detail={"code": "missing_id", "message": "Parameter id wajib diisi"})
            path = service.music_audio_path(track_id)
            return FileResponse(path, media_type=audio_media_type(path.name))

        if resource == "soundboard_audio":
            entry_id = query.get("id", "")
            if not entry_id:
                raise HTTPException(status_code=400, detail={"code": "missing_id", "message": "Parameter id wajib diisi"})
            path = service.soundboard_audio_path(entry_id)
            return FileResponse(path, media_type=audio_media_type(path.name))

        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"Resource tidak dikenal: {resource}"})

    # --- 6. Actions dispatcher --------------------------------------------
    @app.post("/api/actions/{action}", dependencies=protected)
    async def run_action(action: str, request: Request, background_tasks: BackgroundTasks):
        """Jalankan aksi/CRUD aplikasi berdasarkan nama ``action``."""
        data, files = await _read_payload(request)

        # --- engine & lifecycle
        if action == "engine.start":
            try:
                state = await service.start_engine(data.get("username"))
            except MoonGiftError as exc:
                raise HTTPException(status_code=503, detail=exc.to_dict())
            return {"status": state}
        if action == "engine.stop":
            return {"status": await service.stop_engine()}
        if action == "shutdown":
            background_tasks.add_task(_schedule_shutdown, service)
            return {"status": "shutting_down"}

        # --- rules
        if action == "rules.create":
            try:
                allowed = {"gift_name", "gift_id", "command", "multiplier", "cooldown_seconds", "enabled", "min_quantity"}
                rule = Rule(**{key: value for key, value in data.items() if key in allowed})
                created = service.store.create(rule)
            except HTTPException:
                raise
            except (RuleError, MoonGiftError) as exc:
                raise HTTPException(status_code=400, detail=exc.to_dict())
            except Exception as exc:  # noqa: BLE001 - validasi Pydantic/rule error
                raise HTTPException(status_code=400, detail={"code": "rule_error", "message": str(exc)})
            return created.model_dump(mode="json")
        if action == "rules.update":
            rule_id = str(data.get("id") or "")
            return service.store.update(rule_id, _patch_from(data)).model_dump(mode="json")
        if action == "rules.delete":
            rule_id = str(data.get("id") or "")
            service.store.delete(rule_id)
            return {"deleted": rule_id}
        if action == "rules.toggle":
            rule_id = str(data.get("id") or "")
            return service.store.toggle(rule_id).model_dump(mode="json")

        # --- gifts, rcon, simulator
        if action == "gifts.refresh":
            try:
                return await service.refresh_gifts(data.get("username"))
            except MoonGiftError:
                raise
            except Exception as exc:  # noqa: BLE001 - error jaringan/TikTokLive dilaporkan 502
                raise HTTPException(status_code=502, detail={"code": "refresh_failed", "message": str(exc)})
        if action == "rcon.test":
            command = str(data.get("command") or "")
            response = await asyncio.to_thread(service.rcon_test, command)
            return {"response": response}
        if action == "simulate":
            result = await service.simulate(
                str(data.get("gift_name") or ""),
                quantity=max(1, _as_int(data.get("quantity"), 1)),
                username=str(data.get("username") or "simulator"),
                diamond_count=data.get("diamond_count"),
                gift_id=data.get("gift_id"),
            )
            return result.model_dump(mode="json")

        # --- livechat
        if action == "livechat.create":
            entry = await service.simulate_chat(
                str(data.get("username") or "viewer"),
                str(data.get("message") or ""),
            )
            return {"item": entry}
        if action == "livechat.clear":
            service.livechat_clear()
            return {"cleared": True}

        # --- music
        if action == "music.create":
            return service.music_create(
                str(data.get("label") or ""),
                str(data.get("sound") or ""),
                description=str(data.get("description") or ""),
                track_id=(str(data["id"]) if data.get("id") else None),
                enabled=_as_bool(data.get("enabled"), True),
            )
        if action == "music.upload":
            upload = files.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail={"code": "missing_file", "message": "File audio wajib diunggah"})
            return service.music_create_file(
                str(data.get("label") or ""),
                upload.filename or "audio",
                upload.file,
                description=str(data.get("description") or ""),
                track_id=(str(data["id"]) if data.get("id") else None),
                enabled=_as_bool(data.get("enabled"), True),
            )
        if action == "music.replace_audio":
            upload = files.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail={"code": "missing_file", "message": "File audio wajib diunggah"})
            return service.music_replace_audio(str(data.get("id") or ""), upload.filename or "audio", upload.file)
        if action == "music.update":
            return service.music_update(str(data.get("id") or ""), _patch_from(data))
        if action == "music.delete":
            track_id = str(data.get("id") or "")
            service.music_delete(track_id)
            return {"deleted": track_id}
        if action == "music.toggle":
            return service.music_toggle(str(data.get("id") or ""))
        if action == "music.reset":
            return {"items": service.music_reset(), "current": service.music.current}
        if action == "music.play":
            return await asyncio.to_thread(
                service.music_play, str(data.get("track") or ""), str(data.get("player") or "@a")
            )
        if action == "music.stop":
            return await asyncio.to_thread(service.music_stop, str(data.get("player") or "@a"))

        # --- soundboard
        if action == "soundboard.create":
            try:
                entry = SoundEntry(
                    name=str(data.get("name") or ""),
                    sound=str(data.get("sound") or ""),
                    volume=_as_float(data.get("volume"), 1.0),
                    pitch=_as_float(data.get("pitch"), 1.0),
                    gift_name=(data.get("gift_name") or None),
                    enabled=_as_bool(data.get("enabled"), True),
                )
            except Exception as exc:  # noqa: BLE001 - error validasi SoundEntry
                raise HTTPException(status_code=400, detail={"code": "soundboard_error", "message": str(exc)})
            return service.soundboard_create_entry(entry)
        if action == "soundboard.upload":
            upload = files.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail={"code": "missing_file", "message": "File audio wajib diunggah"})
            return service.soundboard_create_file(
                name=str(data.get("name") or ""),
                filename=upload.filename or "audio",
                fileobj=upload.file,
                volume=_as_float(data.get("volume"), 1.0),
                pitch=_as_float(data.get("pitch"), 1.0),
                gift_name=(data.get("gift_name") or None),
                enabled=_as_bool(data.get("enabled"), True),
            )
        if action == "soundboard.replace_audio":
            upload = files.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail={"code": "missing_file", "message": "File audio wajib diunggah"})
            return service.soundboard_replace_audio(str(data.get("id") or ""), upload.filename or "audio", upload.file)
        if action == "soundboard.update":
            return service.soundboard_update(str(data.get("id") or ""), _patch_from(data))
        if action == "soundboard.delete":
            entry_id = str(data.get("id") or "")
            service.soundboard_delete(entry_id)
            return {"deleted": entry_id}
        if action == "soundboard.toggle":
            return service.soundboard_toggle(str(data.get("id") or ""))
        if action == "soundboard.play":
            entry_id = str(data.get("id") or "")
            return await asyncio.to_thread(service.soundboard_play, entry_id)

        # --- website prompt & riwayat dashboard
        if action == "website.save_prompt":
            content = await asyncio.to_thread(service.website_write_prompt, str(data.get("content") or ""))
            return {"content": content}
        if action in {"website.activate", "website.set_primary"}:
            dashboard_id = str(data.get("id") or data.get("dashboard_id") or "")
            if not dashboard_id:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "missing_id", "message": "Field id dashboard wajib diisi"},
                )
            worker = (
                service.website_set_primary_dashboard
                if action == "website.set_primary"
                else service.website_activate_dashboard
            )
            return await asyncio.to_thread(worker, dashboard_id)
        if action == "website.delete":
            dashboard_id = str(data.get("id") or data.get("dashboard_id") or "")
            if not dashboard_id:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "missing_id", "message": "Field id dashboard wajib diisi"},
                )
            return await asyncio.to_thread(service.website_delete_dashboard, dashboard_id)
        if action == "website.rename":
            dashboard_id = str(data.get("id") or data.get("dashboard_id") or "")
            if not dashboard_id:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "missing_id", "message": "Field id dashboard wajib diisi"},
                )
            if "name" not in data and "label" not in data:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "missing_name", "message": "Field name dashboard wajib diisi"},
                )
            raw_name = data.get("name") if "name" in data else data.get("label")
            return await asyncio.to_thread(
                service.website_rename_dashboard, dashboard_id, str(raw_name or "")
            )

        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"Action tidak dikenal: {action}"})

    # --- 7 & 8. Website dashboard ZIP/unzip --------------------------------
    @app.get("/api/website/zip", dependencies=protected)
    async def website_zip(request: Request):
        """Unduh ZIP dashboard aktif, atau dashboard lama lewat ``?id=<dashboard_id>``."""
        dashboard_id = request.query_params.get("id") or request.query_params.get("dashboard") or None
        data = await asyncio.to_thread(service.website_export_zip, dashboard_id)
        return Response(
            content=data,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="moon-gift-website.zip"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/website/unzip", dependencies=protected)
    async def website_unzip(file: Request):
        """Import ZIP dashboard: validasi, backup dashboard lama, lalu ganti folder aktif."""
        data, files = await _read_payload(file)
        upload = files.get("file")
        if upload is None:
            raise HTTPException(status_code=400, detail={"code": "missing_file", "message": "File ZIP wajib diunggah"})
        name = data.get("name") if isinstance(data, dict) else None
        return await asyncio.to_thread(
            service.website_import_zip, upload.file, str(name) if name not in (None, "") else None
        )

    # --- 9. MoonAPI adapter -------------------------------------------------
    @app.post("/api/moonapi/{action}", dependencies=protected)
    async def moonapi_action(action: str, request: Request):
        """Adapter MoonAPI: ``health``, ``request`` generik, atau ``send`` event."""
        data, _files = await _read_payload(request)
        if action == "health":
            path = data.get("path")
            return await asyncio.to_thread(service.moonapi_health, path)
        if action == "request":
            path = str(data.get("path") or "").strip()
            if not path:
                raise HTTPException(status_code=400, detail={"code": "missing_path", "message": "Field path wajib diisi"})
            return await asyncio.to_thread(
                service.moonapi_request,
                str(data.get("method") or "GET"),
                path,
                params=data.get("params"),
                json=data.get("json"),
                headers=data.get("headers"),
            )
        if action == "send":
            return await asyncio.to_thread(
                service.moonapi_send,
                str(data.get("event") or data.get("event_type") or ""),
                data.get("data") if isinstance(data.get("data"), dict) else {},
            )
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"Action MoonAPI tidak dikenal: {action}"})

    # --- 10. WebSocket realtime --------------------------------------------
    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket, token: str | None = Query(default=None)):
        """Alirkan event aplikasi secara realtime ke klien WebSocket."""
        if service.api_token and token != service.api_token:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=200)

        def on_event(payload: dict) -> None:
            """Teruskan payload event dari EventBus ke antrean WebSocket."""
            def push() -> None:
                """Masukkan payload ke antrean tanpa memblokir."""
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
                    await websocket.send_json({"type": "ping"})
        except WebSocketDisconnect:
            pass
        finally:
            unsubscribe()

    # --- Website tampilan (/) & alias /hub/ --------------------------------
    @app.get("/hub")
    async def hub_redirect():
        """Arahkan permintaan /hub ke /hub/."""
        return RedirectResponse(url="/hub/", status_code=307)

    @app.get("/hub/")
    async def hub_index():
        """Sajikan dashboard aktif lewat alias lama /hub/."""
        return _dashboard_response()

    @app.get("/hub/{asset_path:path}")
    async def hub_asset(asset_path: str):
        """Sajikan file statis website kustom lewat alias /hub/."""
        if not service.website.ready:
            raise HTTPException(status_code=404, detail="Not found")
        target = service.website_file(asset_path)
        if target is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    # --- File Web UI / dashboard aktif (bisa diganti lewat Zip/Unzip) ------
    def _dashboard_index_path() -> Path | None:
        """Lokasi index.html dashboard aktif (folder_web) dengan fallback bawaan."""
        active = service.website_file("index.html")
        if active is not None:
            return active
        fallback = WEB_DIR / "index.html"
        return fallback if fallback.is_file() else None

    def _quit_button_html() -> str:
        """Tombol keluar dari dashboard user (/dashboard) menuju panel utama (/)."""
        return (
            '<a id="gift-quit-panel" href="/" target="_top" title="Kembali ke panel utama" '
            'style="position:fixed;right:16px;bottom:16px;z-index:2147483647;display:inline-flex;'
            'align-items:center;gap:6px;padding:10px 16px;border-radius:999px;'
            'background:#111;color:#fff;font:700 13px/1 system-ui,sans-serif;'
            'text-decoration:none;box-shadow:0 6px 20px rgba(0,0,0,.28);border:2px solid #fff;">'
            '✕ Quit ke Panel Utama</a>'
        )

    def _inject_quit_button(html: str) -> str:
        """Sisipkan tombol quit ke HTML dashboard user tanpa merusak konten."""
        if 'id="gift-quit-panel"' in html:
            return html
        snippet = _quit_button_html()
        match = re.search(r"</body\s*>", html, re.IGNORECASE)
        if match:
            return html[: match.start()] + snippet + html[match.start() :]
        match = re.search(r"</html\s*>", html, re.IGNORECASE)
        if match:
            return html[: match.start()] + snippet + html[match.start() :]
        return html + snippet

    def _dashboard_response(inject_quit: bool = False) -> HTMLResponse:
        """Render dashboard aktif dengan token API dan tema awal disisipkan."""
        index_file = _dashboard_index_path()
        if index_file is None:
            return HTMLResponse("<h1>Moon Gift UI belum tersedia</h1>")
        token = service.api_token or ""
        theme = service.settings.tema_dashboard if service.settings.tema_dashboard in ("light", "dark") else "light"
        try:
            html = index_file.read_text(encoding="UTF-8")
        except OSError:
            return HTMLResponse("<h1>Moon Gift UI tidak bisa dibaca</h1>", status_code=500)
        html = html.replace("__GIFT_TOKEN_VALUE__", token).replace("__GIFT_THEME_VALUE__", theme)

        def _versioned_asset_ref(match: re.Match[str]) -> str:
            """Tambahkan ?v=<mtime> agar browser tidak memakai JS/CSS lama dari cache."""
            attr, name = match.group(1), match.group(2)
            version = 1
            for candidate in (service.website_file(name), WEB_DIR / name):
                if candidate is not None and candidate.is_file():
                    try:
                        version = max(1, int(candidate.stat().st_mtime))
                    except OSError:
                        version = 1
                    break
            return f'{attr}="/static/{name}?v={version}"'

        html = re.sub(r'(href|src)="/static/([^"?#]+)(?:\?[^"]*)?"', _versioned_asset_ref, html)
        if inject_quit:
            html = _inject_quit_button(html)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/static/{asset_path:path}")
    async def static_asset(asset_path: str):
        """Sajikan aset dashboard aktif; fallback ke folder web bawaan."""
        target = service.website_file(asset_path)
        if target is None:
            root = WEB_DIR.resolve()
            candidate = (root / asset_path).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                raise HTTPException(status_code=404, detail="Not found")
            if not candidate.is_file():
                raise HTTPException(status_code=404, detail="Not found")
            target = candidate
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    def _panel_response() -> HTMLResponse:
        """Render panel admin permanen di / (tidak ikut terganti ZIP)."""
        index_file = PANEL_DIR / "index.html"
        if not index_file.is_file():
            return HTMLResponse("<h1>Moon Gift Panel belum tersedia</h1>")
        token = service.api_token or ""
        theme = service.settings.tema_dashboard if service.settings.tema_dashboard in ("light", "dark") else "light"
        try:
            html = index_file.read_text(encoding="UTF-8")
        except OSError:
            return HTMLResponse("<h1>Moon Gift Panel tidak bisa dibaca</h1>", status_code=500)
        html = html.replace("__GIFT_TOKEN_VALUE__", token).replace("__GIFT_THEME_VALUE__", theme)

        def _versioned_panel_ref(match: re.Match[str]) -> str:
            """Tambahkan ?v=<mtime> pada aset panel agar cache browser ikut diperbarui."""
            attr, name = match.group(1), match.group(2)
            candidate = PANEL_DIR / name
            try:
                version = max(1, int(candidate.stat().st_mtime))
            except OSError:
                version = 1
            return f'{attr}="/panel/{name}?v={version}"'

        html = re.sub(r'(href|src)="/panel/([^"?#]+)(?:\?[^"]*)?"', _versioned_panel_ref, html)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/panel/{asset_path:path}")
    async def panel_asset(asset_path: str):
        """Sajikan aset panel admin permanen (CSS/JS) dari folder package."""
        root = PANEL_DIR.resolve()
        try:
            candidate = (PANEL_DIR / asset_path).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            raise HTTPException(status_code=404, detail="Not found")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(candidate, headers={"Cache-Control": "no-store"})

    @app.get("/dashboard", response_class=HTMLResponse)
    @app.get("/dashboard/", response_class=HTMLResponse)
    async def dashboard():
        """Dashboard user yang bisa diedit, lengkap dengan tombol quit ke panel utama (/)."""
        return _dashboard_response(inject_quit=True)

    @app.get("/dashboard/{asset_path:path}")
    async def dashboard_asset(asset_path: str):
        """Sajikan aset relatif dashboard user di bawah /dashboard/."""
        if not asset_path:
            return _dashboard_response(inject_quit=True)
        return _preview_asset(asset_path)

    @app.get("/", response_class=HTMLResponse)
    async def index():
        """Panel utama permanen; tidak ikut terganti Zip/Unzip dashboard user."""
        return _panel_response()

    def _preview_asset(asset_path: str = ""):
        """Sajikan aset dashboard aktif untuk preview yang di-embed di panel."""
        if not service.website.ready:
            raise HTTPException(status_code=404, detail="Not found")
        target = service.website_file(asset_path)
        if target is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    @app.get("/preview", response_class=HTMLResponse)
    @app.get("/preview/", response_class=HTMLResponse)
    async def preview_index():
        """Render dashboard aktif user (tanpa UI panel) untuk iframe preview."""
        return _dashboard_response()

    @app.get("/preview/{asset_path:path}")
    async def preview_asset(asset_path: str):
        """Sajikan aset relatif dashboard aktif di bawah /preview/."""
        if not asset_path:
            return _dashboard_response()
        return _preview_asset(asset_path)

    @app.get("/{asset_path:path}")
    async def root_asset(asset_path: str):
        """Sajikan aset website kustom di root (style.css, logic.js, assets/...)."""
        if not service.website.ready:
            raise HTTPException(status_code=404, detail="Not found")
        first = asset_path.split("/", 1)[0]
        if first in {
            "api", "ws", "docs", "redoc", "openapi.json",
            "static", "dashboard", "hub", "panel", "preview",
        }:
            raise HTTPException(status_code=404, detail="Not found")
        target = service.website_file(asset_path)
        if target is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target, headers={"Cache-Control": "no-store"})
    return app


def main() -> None:
    """Entry point ``moon-gift-api``: jalankan server Web/API dengan uvicorn."""
    import uvicorn

    service = GiftService()
    settings = service.settings
    host = os.environ.get("MOON_GIFT_HOST", settings.server_web.alamat)
    port = int(os.environ.get("MOON_GIFT_PORT", settings.server_web.port))
    config = uvicorn.Config(
        create_app(service),
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    service.add_shutdown_hook(lambda: setattr(server, "should_exit", True))
    server.run()


if __name__ == "__main__":
    main()
