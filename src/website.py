"""Penyimpanan website tampilan kustom yang dilayani di ``/``.

Website kustom disimpan di ``website_dir`` (default folder dashboard aktif)
dan dapat diunduh sebagai ZIP (``export_zip``) lalu diunggah kembali
(``import_zip``). Import memvalidasi setiap entri ZIP: path traversal,
symlink, file terenkripsi, ekstensi berbahaya, ukuran berlebih, dan jumlah
file berlebih semuanya ditolak. Sebelum mengganti folder lama, isi dashboard
lama dibackup sebagai ZIP bertimestamp di ``backup_dir``.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import tempfile
import zipfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from errors import WebsiteError

WEBSITE_FILES = ("index.html", "style.css", "logic.js", "prompt.md")
MAX_ZIP_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_EXTRACTED_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_WEBSITE_FILES = 200
MAX_PROMPT_CHARS = 100_000
MAX_DASHBOARD_NAME_CHARS = 80
CHUNK_SIZE = 64 * 1024

ALLOWED_WEBSITE_EXTENSIONS = frozenset(
    {
        ".html",
        ".htm",
        ".css",
        ".js",
        ".mjs",
        ".json",
        ".md",
        ".txt",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".avif",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp3",
        ".wav",
        ".ogg",
        ".mp4",
        ".webm",
    }
)

PLACEHOLDER_HTML = (
    '<!doctype html><html lang="id"><head><meta charset="utf-8">'
    "<title>Moon Gift Website</title></head><body "
    'style="font-family:system-ui,sans-serif;display:grid;place-items:center;'
    'min-height:100vh;margin:0;background:#0f1117;color:#e6e6e6">'
    "<p>websitenya belum gw buat</p></body></html>"
)

STARTER_FILES = {
    "index.html": """<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Moon Gift Website</title>
  <link rel="stylesheet" href="style.css" />
</head>
<body>
  <main class="card">
    <span class="badge">Moon Gift</span>
    <h1>websitenya belum gw buat</h1>
    <p>Edit <code>index.html</code>, <code>style.css</code>, dan <code>logic.js</code>, lalu unggah kembali ZIP-nya lewat tombol <strong>Unzip Website</strong>.</p>
  </main>
  <script src="logic.js"></script>
</body>
</html>
""",
    "style.css": """/* style.css — atur warna, font, dan tata letak website di sini. */
:root { color-scheme: dark; --bg: #0f1117; --card: #171c2b; --text: #ebe8dc; --muted: #8f9ab5; --moon: #ecdfae; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background: radial-gradient(700px 360px at 80% 0%, #1b2444, transparent 70%), var(--bg); color: var(--text); }
.card { width: min(560px, 100%); padding: 2rem; border: 1px solid #263050; border-radius: 16px; background: var(--card); text-align: center; }
.badge { display: inline-block; padding: 0.2rem 0.7rem; border-radius: 999px; background: #2a2614; color: var(--moon); font-size: 0.8rem; }
h1 { margin: 0.9rem 0 0.5rem; font-size: 1.7rem; }
p { margin: 0; color: var(--muted); line-height: 1.6; }
code { color: var(--moon); font-family: ui-monospace, Consolas, monospace; }
""",
    "logic.js": """// logic.js — JavaScript untuk interaksi website.
document.addEventListener("DOMContentLoaded", () => {
  console.log("Website Moon Gift siap diedit.");
});
""",
    "prompt.md": """# Prompt Website Moon Gift

Kamu adalah web designer. Ubah tampilan website di folder ini tanpa mengubah nama file `index.html`, `style.css`, `logic.js`, dan `prompt.md`.

Aturan:
- `index.html` adalah halaman utama.
- `style.css` menyimpan seluruh gaya tampilan.
- `logic.js` menyimpan interaksi JavaScript.
- Jangan memakai library/CDN eksternal agar website tetap jalan offline.
- Pertahankan nuansa gelap Moon Gift dan pastikan tampilan responsif.

Tugas: (tulis permintaan perubahan tampilanmu di sini)
""",
}


def _safe_parts(name: str) -> list[str]:
    """Pecah nama entri ZIP menjadi segmen aman; tolak path absolut/`..`/NUL."""
    if "\x00" in name:
        raise WebsiteError("Nama file di ZIP tidak valid")
    clean = name.replace("\\", "/")
    if clean.startswith("/"):
        raise WebsiteError(f"Path absolut tidak diizinkan di ZIP: {name!r}")
    parts = [part for part in clean.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise WebsiteError(f"Path tidak aman di ZIP: {name!r}")
    return parts


def _atomic_write_text(path: Path, content: str) -> None:
    """Tulis teks UTF-8 ke ``path`` lewat file sementara lalu ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        try:
            with os.fdopen(fd, "w", encoding="UTF-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp_name, path)
        except OSError as exc:
            with suppress(OSError):
                os.unlink(tmp_name)
            raise WebsiteError(f"Gagal menyimpan {path.name}: {exc}") from exc
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def _is_ignored(parts: list[str]) -> bool:
    """Kembalikan ``True`` jika segmen path arsip termasuk file sampah OS."""
    if not parts:
        return True
    if parts[0] == "__MACOSX":
        return True
    return parts[-1] in (".DS_Store", "Thumbs.db")


class WebsiteStore:
    """Pengelola file statis website dan ``prompt.md`` di folder root website."""

    def __init__(self, root: str | Path, backup_dir: str | Path | None = None):
        """Inisialisasi store dengan path folder root website dan folder backup."""
        self.root = Path(root)
        self.backup_dir = Path(backup_dir) if backup_dir is not None else None
        self._memory_names: dict[str, str] = {}

    @property
    def ready(self) -> bool:
        """Kembalikan ``True`` jika ``index.html`` tersedia dan valid."""
        return self.resolve_file("index.html") is not None

    def _names_path(self) -> Path | None:
        """Lokasi file metadata nama dashboard (di folder backup)."""
        return self.backup_dir / ".dashboard_names.json" if self.backup_dir is not None else None

    def _read_names(self) -> dict[str, str]:
        """Baca peta ``dashboard_id -> nama kustom`` dari metadata."""
        path = self._names_path()
        if path is None:
            return dict(self._memory_names)
        try:
            raw = json.loads(path.read_text(encoding="UTF-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(key): str(value) for key, value in raw.items() if isinstance(value, str) and value}

    def _write_names(self, names: dict[str, str]) -> None:
        """Simpan peta nama dashboard secara atomik."""
        path = self._names_path()
        if path is None:
            self._memory_names = dict(names)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, json.dumps(names, ensure_ascii=False, indent=2, sort_keys=True))
        except (OSError, WebsiteError) as exc:
            raise WebsiteError(f"Gagal menyimpan nama dashboard: {exc}") from exc

    @staticmethod
    def _clean_name(name: str) -> str:
        """Rapikan dan validasi nama dashboard buatan pengguna."""
        if not isinstance(name, str):
            raise WebsiteError("Nama dashboard harus berupa teks")
        clean = " ".join(name.split())
        if len(clean) > MAX_DASHBOARD_NAME_CHARS:
            raise WebsiteError(
                f"Nama dashboard terlalu panjang (maksimal {MAX_DASHBOARD_NAME_CHARS} karakter)"
            )
        return clean

    def _active_entry(self, files: list[str] | None = None, names: dict[str, str] | None = None) -> dict:
        """Metadata dashboard yang sedang aktif (folder ``root``)."""
        index = self.resolve_file("index.html")
        stamp = datetime.now(UTC)
        if index is not None:
            with suppress(OSError):
                stamp = datetime.fromtimestamp(index.stat().st_mtime, tz=UTC)
        active_files = self.list_files() if files is None else files
        label_map = self._read_names() if names is None else names
        label = label_map.get("active") or "Dashboard Aktif"
        return {
            "id": "active",
            "name": label,
            "label": label,
            "active": True,
            "primary": True,
            "created_at": stamp.isoformat(),
            "updated_at": stamp.isoformat(),
            "files": active_files,
            "file_count": len(active_files),
            "download_url": "/api/website/zip",
            "rename_action": "website.rename",
            "primary_action": None,
        }

    def _resolve_backup(self, dashboard_id: str) -> Path | None:
        """Cari file ZIP dashboard lama dari id yang aman (tanpa path traversal)."""
        if self.backup_dir is None:
            return None
        raw = str(dashboard_id or "").strip()
        if not raw or "/" in raw or "\\" in raw or "\x00" in raw or ".." in raw:
            return None
        if not raw.endswith(".zip"):
            raw = f"{raw}.zip"
        if not raw.startswith("website-backup-"):
            return None
        try:
            root = self.backup_dir.resolve()
            candidate = (self.backup_dir / raw).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            return None
        if candidate.is_symlink() or not candidate.is_file():
            return None
        return candidate

    def _history_entries(self) -> list[dict]:
        """Daftar metadata dashboard lama dari ZIP backup, terbaru lebih dulu."""
        if self.backup_dir is None or not self.backup_dir.is_dir():
            return []
        found: list[tuple[float, str, Path]] = []
        try:
            paths = list(self.backup_dir.glob("website-backup-*.zip"))
        except OSError:
            return []
        for path in paths:
            if path.is_symlink() or not path.is_file():
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            found.append((mtime, path.name, path))
        found.sort(key=lambda item: (item[0], item[1]), reverse=True)
        names = self._read_names()
        entries: list[dict] = []
        for mtime, _name, path in found:
            stamp = datetime.fromtimestamp(mtime, tz=UTC)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            label = names.get(path.stem) or f"Dashboard {stamp.strftime('%d/%m/%Y %H:%M:%S')}"
            entries.append(
                {
                    "id": path.stem,
                    "name": label,
                    "label": label,
                    "active": False,
                    "primary": False,
                    "created_at": stamp.isoformat(),
                    "updated_at": stamp.isoformat(),
                    "size": size,
                    "download_url": f"/api/website/zip?id={path.stem}",
                    "activate_action": "website.activate",
                    "primary_action": "website.set_primary",
                    "delete_action": "website.delete",
                    "rename_action": "website.rename",
                }
            )
        return entries

    def list_dashboards(self) -> list[dict]:
        """Semua dashboard: yang aktif di urutan pertama, lalu dashboard lama."""
        files = self.list_files()
        return [self._active_entry(files), *self._history_entries()]

    def list_files(self) -> list[str]:
        """Daftar seluruh file non-symlink di dalam folder root website."""
        root = self.root
        if not root.is_dir():
            return []
        files: list[str] = []
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            with suppress(ValueError):
                files.append(path.relative_to(root).as_posix())
        return files

    def info(self) -> dict:
        """Ringkasan website aktif beserta semua dashboard (aktif + lama)."""
        files = self.list_files()
        names = self._read_names()
        dashboards = [self._active_entry(files, names), *self._history_entries()]
        return {
            "ready": self.ready,
            "url": "/",
            "files": files,
            "required_files": list(WEBSITE_FILES),
            "zip_name": "moon-gift-website.zip",
            "active_id": "active",
            "primary_id": "active",
            "dashboards": dashboards,
            "history": [item for item in dashboards if not item["active"]],
        }

    def read_prompt(self) -> str:
        """Baca isi ``prompt.md`` atau kembalikan template bawaan jika belum ada."""
        path = self.resolve_file("prompt.md")
        if path is None:
            return STARTER_FILES["prompt.md"]
        try:
            return path.read_text(encoding="UTF-8")
        except OSError as exc:
            raise WebsiteError(f"Gagal membaca prompt.md: {exc}") from exc

    def write_prompt(self, content: str) -> str:
        """Validasi panjang teks lalu simpan isi ``prompt.md`` secara atomik."""
        if not isinstance(content, str):
            raise WebsiteError("Isi prompt.md harus berupa teks")
        if len(content) > MAX_PROMPT_CHARS:
            raise WebsiteError(
                f"Isi prompt.md terlalu panjang (maksimal {MAX_PROMPT_CHARS} karakter)"
            )
        _atomic_write_text(self.root / "prompt.md", content)
        return content

    def resolve_file(self, rel_path: str = "") -> Path | None:
        """Resolve path relatif terhadap folder website; ``None`` jika tidak aman."""
        rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not rel:
            rel = "index.html"
        if rel.endswith("/"):
            rel += "index.html"
        if "\x00" in rel or any(part == ".." for part in rel.split("/")):
            return None
        root = self.root.resolve()
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return None
        if not target.is_file():
            return None
        return target

    def export_zip(self, dashboard_id: str | None = None) -> bytes:
        """Buat ZIP dashboard aktif, atau unduh ZIP dashboard lama berdasarkan id."""
        if dashboard_id not in (None, "", "active"):
            backup = self._resolve_backup(str(dashboard_id))
            if backup is None:
                raise WebsiteError("Dashboard tidak ditemukan")
            try:
                return backup.read_bytes()
            except OSError as exc:
                raise WebsiteError(f"Gagal membaca ZIP dashboard: {exc}") from exc
        buffer = io.BytesIO()
        written: set[str] = set()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for rel in self.list_files():
                path = self.root / rel
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                archive.writestr(rel, data)
                written.add(rel)
            for name in WEBSITE_FILES:
                if name not in written:
                    archive.writestr(name, STARTER_FILES[name])
        return buffer.getvalue()

    def _backup_current(self) -> Path | None:
        """Simpan ZIP dashboard lama ke ``backup_dir`` sebelum diganti."""
        if self.backup_dir is None or not self.root.is_dir():
            return None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.backup_dir / f"website-backup-{stamp}.zip"
        counter = 1
        while target.exists():
            target = self.backup_dir / f"website-backup-{stamp}-{counter}.zip"
            counter += 1
        tmp_name: str | None = None
        try:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            data = self.export_zip()
            fd, tmp_name = tempfile.mkstemp(prefix=".website-backup-", suffix=".tmp", dir=self.backup_dir)
            with os.fdopen(fd, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp_name, target)
            tmp_name = None
        except (OSError, WebsiteError):
            if tmp_name is not None:
                with suppress(OSError):
                    os.unlink(tmp_name)
            return None
        # Bawa nama kustom dashboard aktif ke entri riwayat barunya.
        names = self._read_names()
        active_name = names.get("active")
        if active_name:
            names[target.stem] = active_name
            with suppress(WebsiteError):
                self._write_names(names)
        return target

    def rename_dashboard(self, dashboard_id: str, name: str) -> dict:
        """Beri nama kustom untuk dashboard aktif atau dashboard lama.

        Nama kosong akan menghapus nama kustom dan memakai label bawaan lagi.
        """
        key = str(dashboard_id or "").strip()
        if key != "active":
            backup = self._resolve_backup(key)
            if backup is None:
                raise WebsiteError("Dashboard tidak ditemukan")
            key = backup.stem
        clean = self._clean_name(name)
        names = self._read_names()
        if clean:
            names[key] = clean
        else:
            names.pop(key, None)
        self._write_names(names)
        entry = next((item for item in self.list_dashboards() if item["id"] == key), None)
        if entry is None:  # dashboard aktif tetap ada meski index.html belum siap
            entry = self._active_entry()
        return {
            "id": key,
            "name": entry["name"],
            "label": entry["label"],
            "dashboard": entry,
        }

    def activate_dashboard(self, dashboard_id: str) -> dict:
        """Jadikan dashboard lama (ZIP backup) sebagai dashboard aktif."""
        backup = self._resolve_backup(dashboard_id)
        if backup is None:
            raise WebsiteError("Dashboard tidak ditemukan")
        restored_id = backup.stem
        restored_name = self._read_names().get(restored_id)
        try:
            with backup.open("rb") as source:
                result = self.import_zip(source, name=restored_name)
        except OSError as exc:
            raise WebsiteError(f"Gagal membaca ZIP dashboard: {exc}") from exc
        # Dashboard yang dipulihkan sekarang menjadi aktif, jadi entri lamanya
        # dihapus agar tidak tampil dobel; dashboard sebelumnya sudah dibackup.
        removed = True
        try:
            backup.unlink()
        except OSError:
            removed = False
        if removed:
            names = self._read_names()
            names.pop(restored_id, None)
            with suppress(WebsiteError):
                self._write_names(names)
        return {
            **self.info(),
            "backup": result.get("backup"),
            "activated": restored_id,
            "primary_id": "active",
        }

    def set_primary_dashboard(self, dashboard_id: str) -> dict:
        """Tetapkan dashboard pilihan sebagai primary (yang tampil di ``/``).

        Dashboard lama yang dipilih akan dipulihkan menjadi dashboard aktif,
        sedangkan dashboard aktif sebelumnya otomatis masuk riwayat.
        """
        key = str(dashboard_id or "").strip()
        if key == "active":
            return {
                **self.info(),
                "backup": None,
                "activated": "active",
                "primary_id": "active",
            }
        if self._resolve_backup(key) is None:
            raise WebsiteError("Dashboard tidak ditemukan")
        return self.activate_dashboard(key)

    def delete_dashboard(self, dashboard_id: str) -> dict:
        """Hapus satu dashboard lama dari riwayat (dashboard aktif tidak bisa)."""
        backup = self._resolve_backup(dashboard_id)
        if backup is None:
            raise WebsiteError("Dashboard tidak ditemukan")
        removed = backup.stem
        try:
            backup.unlink()
        except OSError as exc:
            raise WebsiteError(f"Gagal menghapus dashboard lama: {exc}") from exc
        names = self._read_names()
        if names.pop(removed, None) is not None:
            with suppress(WebsiteError):
                self._write_names(names)
        return {"deleted": removed}

    def import_zip(self, source: BinaryIO, name: str | None = None) -> dict:
        """Validasi, backup dashboard lama, lalu ekstrak ZIP dan ganti folder lama.

        ``name`` opsional untuk langsung memberi nama dashboard baru.
        """
        new_name = self._clean_name(name) if name is not None else None
        try:
            raw = source.read(MAX_ZIP_BYTES + 1)
        except OSError as exc:
            raise WebsiteError(f"Gagal membaca file ZIP: {exc}") from exc
        if not raw:
            raise WebsiteError("File ZIP kosong")
        if len(raw) > MAX_ZIP_BYTES:
            limit_mb = MAX_ZIP_BYTES // (1024 * 1024)
            raise WebsiteError(f"Ukuran ZIP melebihi batas {limit_mb} MB")
        try:
            archive = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile as exc:
            raise WebsiteError("File bukan ZIP yang valid") from exc

        entries: list[tuple[zipfile.ZipInfo, list[str]]] = []
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                if info.flag_bits & 1:
                    raise WebsiteError(f"ZIP terenkripsi tidak didukung: {info.filename!r}")
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise WebsiteError(f"ZIP tidak boleh berisi symlink: {info.filename!r}")
                parts = _safe_parts(info.filename)
                if _is_ignored(parts):
                    continue
                if not parts:
                    continue
                ext = PurePosixPath(*parts).suffix.lower()
                if ext not in ALLOWED_WEBSITE_EXTENSIONS:
                    raise WebsiteError(
                        f"Tipe file tidak diizinkan di website: {info.filename!r} "
                        f"({ext if ext else 'tanpa ekstensi'})"
                    )
                entries.append((info, parts))

            if not entries:
                raise WebsiteError("ZIP kosong atau tidak berisi file website")
            if len(entries) > MAX_WEBSITE_FILES:
                raise WebsiteError(
                    f"Jumlah file di ZIP melebihi batas {MAX_WEBSITE_FILES}"
                )

            # Boleh ada satu folder pembungkus tunggal; lepas otomatis.
            if all(len(parts) >= 2 for _, parts in entries):
                first = entries[0][1][0]
                if all(parts[0] == first for _, parts in entries):
                    entries = [(info, parts[1:]) for info, parts in entries]

            names = {"/".join(parts) for _, parts in entries}
            if "index.html" not in names:
                raise WebsiteError("ZIP harus berisi index.html di bagian paling atas")

            self.root.parent.mkdir(parents=True, exist_ok=True)
            tmp_dir = Path(tempfile.mkdtemp(prefix=".website-", dir=self.root.parent))
            backup_zip: Path | None = None
            backup_to_delete: Path | None = None
            try:
                total = 0
                for info, parts in entries:
                    if info.file_size > MAX_EXTRACTED_BYTES:
                        raise WebsiteError("Isi ZIP terlalu besar setelah diekstrak")
                    dest = tmp_dir.joinpath(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        dest.resolve().relative_to(tmp_dir.resolve())
                    except ValueError as exc:
                        raise WebsiteError("Path file di luar folder website") from exc
                    try:
                        with archive.open(info) as src, open(dest, "wb") as out:
                            while chunk := src.read(CHUNK_SIZE):
                                total += len(chunk)
                                if total > MAX_EXTRACTED_BYTES:
                                    raise WebsiteError(
                                        "Isi ZIP melebihi batas ukuran setelah diekstrak"
                                    )
                                out.write(chunk)
                    except WebsiteError:
                        raise
                    except (zipfile.BadZipFile, OSError) as exc:
                        raise WebsiteError(f"Gagal mengekstrak ZIP: {exc}") from exc
                if self.root.exists():
                    backup_zip = self._backup_current()
                    backup = self.root.parent / f".website-old-{uuid4().hex}"
                    os.replace(self.root, backup)
                    backup_to_delete = backup
                try:
                    os.replace(tmp_dir, self.root)
                except OSError:
                    # Kembalikan website lama bila penggantian gagal.
                    if backup is not None and backup.exists() and not self.root.exists():
                        os.replace(backup, self.root)
                        backup_to_delete = None
                    raise
                if backup_to_delete is not None:
                    shutil.rmtree(backup_to_delete, ignore_errors=True)
                    backup_to_delete = None
            except WebsiteError:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise
            except OSError as exc:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise WebsiteError(f"Gagal menyimpan website: {exc}") from exc
            except BaseException:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise
            finally:
                # Selalu bersihkan sisa folder sementara / backup.
                if tmp_dir.exists():
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                if backup_to_delete is not None:
                    shutil.rmtree(backup_to_delete, ignore_errors=True)
        meta = self._read_names()
        if new_name:
            meta["active"] = new_name
        else:
            meta.pop("active", None)
        self._write_names(meta)
        return {**self.info(), "backup": str(backup_zip) if backup_zip is not None else None}
