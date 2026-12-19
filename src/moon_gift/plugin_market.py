"""Klien Plugin Hub: ambil katalog & unduh plugin dari website statis lokal.

Website statis Plugin Hub dilayani di localhost oleh API Moon Gift pada
``/hub/`` (folder ``plugin_hub_site/``). Struktur website:

    plugin_hub_site/
      index.html
      catalog.json        daftar plugin (id, name, version, description, file)
      plugins/<id>.py     file plugin Python

Kelas ``PluginMarket`` mengambil ``catalog.json`` lalu mengunduh file plugin
yang dipilih ke folder ``plugins/``. URL unduhan dibatasi tetap di bawah base
URL hub (tidak boleh ``..`` atau host lain), ukuran dibatasi, dan isi file
diperiksa bisa di-compile sebelum ditulis.
"""

from __future__ import annotations

import os
import tempfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from moon_gift.errors import PluginError
from moon_gift.plugin_hub import ID_RE

MAX_CATALOG_BYTES = 1024 * 1024  # 1 MB
MAX_PLUGIN_BYTES = 256 * 1024  # 256 KB
CATALOG_NAME = "catalog.json"


def _normalize_base_url(value: str) -> str:
    base = str(value or "").strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise PluginError(f"URL Plugin Hub tidak valid: {value!r}")
    if parsed.query or parsed.fragment:
        raise PluginError("URL Plugin Hub tidak boleh berisi query/fragment")
    return base


def _download_url(base: str, raw_file: str, plugin_id: str) -> str:
    """Bangun URL unduhan dan pastikan tetap di bawah base URL hub."""
    file_part = str(raw_file or "").strip()
    if not file_part or "\\" in file_part or file_part.startswith("/") or "://" in file_part:
        raise PluginError(f"File plugin {plugin_id!r} di katalog tidak valid")
    segments = file_part.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise PluginError(f"File plugin {plugin_id!r} di katalog tidak aman")
    url = urljoin(base + "/", file_part)
    base_parsed, url_parsed = urlparse(base), urlparse(url)
    base_prefix = base_parsed.path.rstrip("/") + "/"
    if (
        url_parsed.scheme != base_parsed.scheme
        or url_parsed.netloc != base_parsed.netloc
        or not url_parsed.path.startswith(base_prefix)
    ):
        raise PluginError(f"URL plugin {plugin_id!r} keluar dari website Plugin Hub")
    return url


def _normalize_entry(base: str, raw: object) -> dict:
    if not isinstance(raw, dict):
        raise PluginError("Entri katalog plugin harus berupa object")
    plugin_id = str(raw.get("id") or "").strip().lower()
    if not ID_RE.match(plugin_id):
        raise PluginError(f"Id plugin di katalog tidak valid: {plugin_id!r}")
    file_part = str(raw.get("file") or "").strip()
    if not file_part: raise PluginError(f"Plugin {plugin_id!r} tidak punya field file")
    if not file_part.endswith(".py"):
        raise PluginError(f"File plugin {plugin_id!r} harus berekstensi .py")
    hooks = raw.get("hooks")
    if not isinstance(hooks, list): hooks = []
    return {
        "id": plugin_id,
        "name": str(raw.get("name") or plugin_id)[:80],
        "version": str(raw.get("version") or "0.0.0")[:32],
        "description": str(raw.get("description") or "")[:300],
        "author": str(raw.get("author") or "")[:60],
        "hooks": [str(hook) for hook in hooks if isinstance(hook, str)][:12],
        "file": file_part,
        "download_url": _download_url(base, file_part, plugin_id),
    }


class PluginMarket:
    """Pengambil katalog & pengunduh plugin dari website statis Plugin Hub."""

    def __init__(self, base_url: str, plugins_dir: str | Path):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.plugins_dir = Path(plugins_dir)

    def _client(self, timeout: float, transport=None) -> httpx.Client:
        return httpx.Client(timeout=timeout, follow_redirects=True, transport=transport)

    def fetch_catalog(
        self, *, timeout: float = 5.0, transport: httpx.BaseTransport | None = None
    ) -> list[dict]:
        """Ambil ``catalog.json`` dari website hub dan kembalikan daftar plugin rapi."""
        base = _normalize_base_url(self.base_url)
        url = f"{base}/{CATALOG_NAME}"
        try:
            with self._client(timeout, transport) as client:
                response = client.get(url)
        except httpx.HTTPError as exc:
            raise PluginError(f"Plugin Hub tidak bisa dihubungi ({url}): {exc}") from exc
        if response.status_code != 200:
            raise PluginError(f"Plugin Hub membalas HTTP {response.status_code} untuk {url}")
        if len(response.content) > MAX_CATALOG_BYTES:
            raise PluginError("Katalog Plugin Hub terlalu besar")
        try:
            raw = response.json()
        except ValueError as exc:
            raise PluginError("Katalog Plugin Hub bukan JSON yang valid") from exc
        items = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            raise PluginError("Format katalog Plugin Hub harus berupa list atau {items: [...]}")
        result: list[dict] = []
        seen: set[str] = set()
        for item in items:
            entry = _normalize_entry(base, item)
            if entry["id"] in seen: continue
            seen.add(entry["id"])
            result.append(entry)
        return result

    def install(
        self,
        plugin_id: str,
        *,
        overwrite: bool = False,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> dict:
        """Unduh satu plugin dari website hub lalu tulis ke ``plugins/<id>.py``."""
        plugin_id = str(plugin_id or "").strip().lower()
        if not ID_RE.match(plugin_id):
            raise PluginError(f"Id plugin tidak valid: {plugin_id!r}")
        catalog = self.fetch_catalog(timeout=timeout, transport=transport)
        entry = next((item for item in catalog if item["id"] == plugin_id), None)
        if entry is None: raise PluginError(f"Plugin {plugin_id!r} tidak ada di katalog Plugin Hub")

        target = self.plugins_dir / f"{plugin_id}.py"
        if target.exists() and not overwrite:
            raise PluginError(
                f"Plugin {plugin_id!r} sudah terpasang; pakai opsi overwrite untuk menimpa"
            )
        try:
            with self._client(timeout, transport) as client:
                response = client.get(entry["download_url"])
        except httpx.HTTPError as exc:
            raise PluginError(f"Gagal mengunduh plugin {plugin_id!r}: {exc}") from exc
        if response.status_code != 200:
            raise PluginError(
                f"Gagal mengunduh plugin {plugin_id!r}: HTTP {response.status_code}"
            )
        content = response.content
        if not content: raise PluginError(f"File plugin {plugin_id!r} kosong")
        if len(content) > MAX_PLUGIN_BYTES: raise PluginError(f"File plugin {plugin_id!r} terlalu besar")
        try:
            source = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PluginError(f"File plugin {plugin_id!r} bukan teks UTF-8") from exc
        try:
            compile(source, f"{plugin_id}.py", "exec")
        except SyntaxError as exc:
            raise PluginError(f"File plugin {plugin_id!r} tidak bisa di-compile: {exc}") from exc

        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{plugin_id}.", suffix=".tmp", dir=self.plugins_dir)
        try:
            with os.fdopen(fd, "w", encoding="UTF-8") as file:
                file.write(source)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp_name, target)
        except OSError as exc:
            with suppress(OSError):
                os.unlink(tmp_name)
            raise PluginError(f"Gagal menyimpan plugin {plugin_id!r}: {exc}") from exc
        return {**entry, "path": str(target)}
