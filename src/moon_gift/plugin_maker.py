"""Plugin Maker: buat kerangka file plugin baru dari template.

Cukup panggil ``create_plugin(folder, nama, deskripsi)``; hasilnya file
``plugins/<slug>.py`` yang langsung bisa dimuat Plugin Hub.
"""

from __future__ import annotations

import re
from pathlib import Path

from moon_gift.errors import PluginError
from moon_gift.plugin_hub import ID_RE

PLUGIN_TEMPLATE = '''"""Plugin Moon Gift dibuat oleh Plugin Maker.

Hook yang tersedia (hapus yang tidak dipakai):
- on_load(ctx) / on_unload(ctx)
- on_gift(event, ctx)  -> event berisi gift_name, username, diamond_count, repeat_count
- on_chat(message, ctx) -> message berisi username, message, timestamp

Aksi ctx: send_command(cmd), say(text), play_sound(sound, pitch=, volume=), log(msg)
"""

from __future__ import annotations

NAME = __NAME__
VERSION = "1.0.0"
DESCRIPTION = __DESCRIPTION__


def on_load(ctx) -> None:
    ctx.log("plugin dimuat")


def on_gift(event, ctx) -> None:
    # Contoh: balas gift tertentu dengan pesan di Minecraft.
    if event.get("gift_name") == "Heart Me":
        ctx.say(f"{event.get('username', '?')} mengirim Heart Me!")


def on_chat(message, ctx) -> None:
    # Contoh: log chat ke log aplikasi.
    pass


def on_unload(ctx) -> None:
    ctx.log("plugin dilepas")
'''


def slugify(name: str) -> str:
    """Ubah nama plugin menjadi id huruf kecil yang aman untuk nama file."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if slug and not slug[0].isalpha(): slug = f"plugin_{slug}"
    return slug[:32].rstrip("_")


def create_plugin(plugins_dir: str | Path, name: str, description: str = "") -> dict:
    """Tulis file plugin baru; tolak nama kosong, tidak valid, atau duplikat."""
    clean_name = " ".join(str(name or "").split())
    if not clean_name: raise PluginError("Nama plugin tidak boleh kosong")
    if len(clean_name) > 60: raise PluginError("Nama plugin maksimal 60 karakter")
    clean_desc = " ".join(str(description or "").split())[:200]

    slug = slugify(clean_name)
    if not ID_RE.match(slug): raise PluginError("Nama plugin tidak valid")
    folder = Path(plugins_dir)
    path = (folder / f"{slug}.py").resolve()
    if path.parent != folder.resolve(): raise PluginError("Path plugin tidak aman")
    if path.exists(): raise PluginError(f"Plugin {slug} sudah ada")

    source = (
        PLUGIN_TEMPLATE.replace("__NAME__", repr(clean_name))
        .replace("__DESCRIPTION__", repr(clean_desc))
    )
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="UTF-8")
    return {"id": slug, "name": clean_name, "description": clean_desc, "path": str(path), "file": path.name}
