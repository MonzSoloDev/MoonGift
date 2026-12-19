"""Plugin Hub: memuat plugin Python lokal dari folder ``plugins/``.

Plugin adalah file ``<id>.py`` berisi konstanta ``NAME``, ``VERSION``,
``DESCRIPTION`` dan fungsi hook opsional:
- ``on_load(ctx)`` / ``on_unload(ctx)``
- ``on_gift(event, ctx)`` / ``on_chat(message, ctx)``

Plugin berjalan di proses yang sama (hanya pasang plugin tepercaya). Untuk
mendaftar/melihat metadata tanpa mengeksekusi file, Hub membaca AST dulu;
modul baru benar-benar di-import saat plugin diaktifkan.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import logging
import re
import sys
import threading
from pathlib import Path

from moon_gift.commands import MAX_COMMAND_LENGTH, validate_command
from moon_gift.errors import PluginError
from moon_gift.logging_setup import log_event
from moon_gift.soundboard import build_sound_command
from moon_gift.storage import atomic_write_json, read_json

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
HOOKS = ("on_load", "on_unload", "on_gift", "on_chat")


class PluginContext:
    """Aksi terbatas yang boleh dipanggil plugin (command tetap divalidasi)."""

    def __init__(self, hub: PluginHub, plugin_id: str):
        self.id = plugin_id
        self._hub = hub

    def send_command(self, command: str) -> str:
        return self._hub._send_command(validate_command(command))

    def say(self, text: str) -> str:
        clean = " ".join(str(text or "").split())
        if not clean: raise ValueError("Teks say kosong")
        command = f"say {clean}"
        if len(command) > MAX_COMMAND_LENGTH: raise ValueError("Teks say terlalu panjang")
        return self.send_command(command)

    def play_sound(self, sound: str, *, pitch: float = 1.0, volume: float = 1.0,
                   player: str | None = None) -> str:
        return self._hub._send_command(
            build_sound_command(sound, player=player or self._hub.target_player, volume=volume, pitch=pitch)
        )

    def log(self, message: str, **fields) -> None:
        if self._hub.logger: log_event(self._hub.logger, f"plugin {self.id}: {message}", **fields)

    @property
    def settings(self) -> dict:
        return self._hub.settings_provider()


class PluginHub:
    """Menemukan, memuat, mengaktifkan, dan memanggil hook plugin lokal."""

    def __init__(
        self,
        plugins_dir: str | Path = "plugins",
        state_path: str | Path = "data/plugins.json",
        *,
        rcon=None,
        bus=None,
        logger: logging.Logger | None = None,
        settings_provider=None,
        target_player: str = "@p",
    ):
        self.dir = Path(plugins_dir)
        self.state_path = Path(state_path)
        self.rcon = rcon
        self.bus = bus
        self.logger = logger
        self.settings_provider = settings_provider or dict
        self.target_player = target_player
        self._lock = threading.RLock()
        self._loaded: dict[str, dict] = {}
        self._errors: dict[str, str] = {}
        self._state: dict[str, bool] = self._load_state()

    # --- state & metadata ---------------------------------------------------
    def _load_state(self) -> dict[str, bool]:
        try: raw = read_json(self.state_path, default={})
        except Exception: return {}  # noqa: BLE001 - state rusak dianggap default
        if not isinstance(raw, dict): return {}
        return {str(key): bool(value) for key, value in raw.items() if ID_RE.match(str(key))}

    def _save_state(self) -> None:
        atomic_write_json(self.state_path, self._state)

    def _path(self, plugin_id: str) -> Path:
        if not ID_RE.match(plugin_id or ""): raise ValueError(f"Id plugin tidak valid: {plugin_id!r}")
        root = self.dir.resolve()
        path = (self.dir / f"{plugin_id}.py").resolve()
        if path.parent != root: raise ValueError("Path plugin di luar folder plugins")
        return path

    @staticmethod
    def _read_meta(path: Path) -> dict:
        """Ambil konstanta & nama hook via AST tanpa mengeksekusi plugin."""
        meta = {"name": path.stem, "version": "0.0.0", "description": "", "hooks": [], "error": None}
        try: tree = ast.parse(path.read_text(encoding="UTF-8"))
        except Exception as exc:  # noqa: BLE001 - file plugin bisa rusak
            meta["error"] = f"gagal dibaca: {exc}"
            return meta
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                key = node.targets[0].id
                if key in ("NAME", "VERSION", "DESCRIPTION"):
                    try: value = ast.literal_eval(node.value)
                    except (ValueError, TypeError, SyntaxError): continue  # konstanta non-literal
                    meta[key.lower()] = str(value)
            elif isinstance(node, ast.FunctionDef) and node.name in HOOKS:
                meta["hooks"].append(node.name)
        return meta

    def _enabled(self, plugin_id: str) -> bool:
        return self._state.get(plugin_id, True)

    def list_plugins(self) -> list[dict]:
        """Daftar plugin di folder (tanpa mengeksekusi kode)."""
        if not self.dir.exists(): return []
        items: list[dict] = []
        with self._lock:
            for path in sorted(self.dir.glob("*.py")):
                if path.name.startswith("_"): continue
                pid = path.stem
                if not ID_RE.match(pid): continue
                meta = self._read_meta(path)
                items.append({
                    "id": pid,
                    "name": meta["name"] or pid,
                    "version": meta["version"],
                    "description": meta["description"],
                    "hooks": meta["hooks"],
                    "enabled": self._enabled(pid),
                    "loaded": pid in self._loaded,
                    "error": self._errors.get(pid) or meta["error"],
                })
        return items

    # --- load/unload --------------------------------------------------------
    def _send_command(self, command: str) -> str:
        if self.rcon is None: raise RuntimeError("RCON belum siap")
        return self.rcon.command(command)

    def _publish(self, action: str, plugin_id: str, **data) -> None:
        if self.bus is not None:
            self.bus.publish("plugin_event", {"plugin": plugin_id, "action": action, **data})

    def load(self, plugin_id: str) -> dict:
        """Import file plugin lalu panggil ``on_load`` bila ada."""
        path = self._path(plugin_id)
        if not path.exists(): raise PluginError(f"Plugin {plugin_id} tidak ditemukan")
        with self._lock:
            if plugin_id in self._loaded: return self._info(plugin_id)
            module_name = f"moon_gift_plugin_{plugin_id}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, path)
                if spec is None or spec.loader is None: raise RuntimeError("loader tidak tersedia")
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                context = PluginContext(self, plugin_id)
                loader = getattr(module, "on_load", None)
                if callable(loader): loader(context)
            except Exception as exc:  # plugin rusak tidak boleh mematikan app
                sys.modules.pop(module_name, None)
                self._errors[plugin_id] = str(exc)
                if self.logger: log_event(self.logger, "plugin load failed", level=40, plugin=plugin_id, error=str(exc))
                self._publish("error", plugin_id, error=str(exc))
                raise PluginError(f"Gagal memuat plugin {plugin_id}: {exc}") from exc
            self._errors.pop(plugin_id, None)
            self._loaded[plugin_id] = {"module": module, "context": context, "name": module_name}
            if self.logger: log_event(self.logger, "plugin loaded", plugin=plugin_id)
            self._publish("loaded", plugin_id)
        return self._info(plugin_id)

    def _info(self, plugin_id: str) -> dict:
        for item in self.list_plugins():
            if item["id"] == plugin_id: return item
        return {"id": plugin_id, "loaded": plugin_id in self._loaded}

    def unload(self, plugin_id: str) -> dict:
        with self._lock:
            entry = self._loaded.pop(plugin_id, None)
            if entry is not None:
                try:
                    unloader = getattr(entry["module"], "on_unload", None)
                    if callable(unloader): unloader(entry["context"])
                except Exception as exc:  # noqa: BLE001 - unload tetap dianggap selesai
                    self._errors[plugin_id] = str(exc)
                sys.modules.pop(entry["name"], None)
                if self.logger: log_event(self.logger, "plugin unloaded", plugin=plugin_id)
                self._publish("unloaded", plugin_id)
        return self._info(plugin_id)

    def reload(self, plugin_id: str) -> dict:
        self.unload(plugin_id)
        return self.load(plugin_id)

    def enable(self, plugin_id: str) -> dict:
        path = self._path(plugin_id)  # validasi id/path dulu
        if not path.exists(): raise PluginError(f"Plugin {plugin_id} tidak ditemukan")
        with self._lock:
            self._state[plugin_id] = True
            self._save_state()
        self._publish("enabled", plugin_id)
        return self.load(plugin_id)

    def disable(self, plugin_id: str) -> dict:
        self._path(plugin_id)
        with self._lock:
            self._state[plugin_id] = False
            self._save_state()
        self.unload(plugin_id)
        self._publish("disabled", plugin_id)
        return self._info(plugin_id)

    def load_all(self) -> list[dict]:
        """Muat semua plugin yang aktif (dipanggil sekali saat aplikasi mulai)."""
        loaded: list[dict] = []
        for item in self.list_plugins():
            if not item["enabled"]: continue
            try: loaded.append(self.load(item["id"]))
            except PluginError: continue  # error sudah dicatat di _errors
        return loaded

    def loaded_count(self) -> int:
        with self._lock: return len(self._loaded)

    # --- hooks --------------------------------------------------------------
    def _dispatch_sync(self, hook: str, payload) -> None:
        with self._lock:
            loaded = list(self._loaded.items())
        for plugin_id, entry in loaded:
            fn = getattr(entry["module"], hook, None)
            if not callable(fn): continue
            try: fn(payload, entry["context"])
            except Exception as exc:  # noqa: BLE001 - plugin error diisolasi
                self._errors[plugin_id] = str(exc)
                if self.logger:
                    log_event(self.logger, "plugin hook failed", level=40, plugin=plugin_id, hook=hook, error=str(exc))
                self._publish("error", plugin_id, hook=hook, error=str(exc))

    async def dispatch(self, hook: str, payload) -> None:
        """Panggil hook plugin tanpa memblokir event loop (jika ada plugin)."""
        if not self._loaded: return
        await asyncio.to_thread(self._dispatch_sync, hook, payload)
