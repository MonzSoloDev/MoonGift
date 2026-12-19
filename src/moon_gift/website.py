"""Kelola tampilan website yang dilayani di ``/hub/``.

Website disimpan di folder ``website_dir`` (default ``data/website``) dan
berisi file statis yang bisa diubah pengguna. Pengguna mengunduh ZIP berisi
``index.html``, ``style.css``, ``logic.js``, dan ``prompt.md``, mengeditnya di
komputer, lalu mengunggah kembali ZIP tersebut. Kalau folder website belum
berisi ``index.html``, ``/hub/`` menampilkan halaman placeholder.

Import ZIP divalidasi ketat: nama file tidak boleh keluar folder website,
symlink dan ekstensi berbahaya ditolak, ukuran dibatasi, dan file ditulis ke
folder sementara dulu sebelum menggantikan website lama.
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import tempfile
import zipfile
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from moon_gift.errors import WebsiteError

WEBSITE_FILES = ("index.html", "style.css", "logic.js", "prompt.md")
MAX_ZIP_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_EXTRACTED_BYTES = 25 * 1024 * 1024  # 25 MB total setelah diekstrak
MAX_WEBSITE_FILES = 200
MAX_PROMPT_CHARS = 100_000  # batas panjang isi prompt.md
CHUNK_SIZE = 64 * 1024

# Ekstensi yang aman untuk website statis (tanpa file eksekusi/server).
ALLOWED_WEBSITE_EXTENSIONS = frozenset({
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".md", ".txt",
    ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".avif",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".ogg", ".wav", ".mp4", ".webm",
})

PLACEHOLDER_HTML = (
    '<!doctype html><html lang="id"><head><meta charset="utf-8">'
    "<title>Moon Gift Plugin Hub</title></head>"
    '<body style="font-family:system-ui,sans-serif;display:grid;'
    'place-items:center;min-height:100vh;margin:0;background:#0f1117;color:#e6e6e6">'
    "<p>websitenya belum gw buat</p></body></html>"
)

# Template awal yang ikut diunduh saat tombol "Zip Website" ditekan.
STARTER_FILES: dict[str, str] = {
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
    """Pecah nama path ZIP dan tolak path absolut / ``..``."""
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
    """Tulis file teks secara atomic supaya prompt.md tidak rusak setengah jalan."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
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
    """Abaikan metadata OS yang sering ikut saat folder di-zip manual."""
    if not parts:
        return True
    if parts[0] == "__MACOSX":
        return True
    return parts[-1] in (".DS_Store", "Thumbs.db")


class WebsiteStore:
    """Baca/tulis file website kustom di satu folder."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    @property
    def ready(self) -> bool:
        """True jika website kustom sudah punya ``index.html``."""
        return self.resolve_file("index.html") is not None

    def list_files(self) -> list[str]:
        """Daftar file relatif website (tanpa symlink), terurut."""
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
        """Ringkasan website untuk API/Web UI."""
        files = self.list_files()
        return {
            "ready": self.ready,
            "url": "/hub/",
            "files": files,
            "required_files": list(WEBSITE_FILES),
            "zip_name": "moon-gift-website.zip",
        }

    def read_prompt(self) -> str:
        """Baca isi prompt.md; kembalikan template awal bila belum ada."""
        path = self.resolve_file("prompt.md")
        if path is None:
            return STARTER_FILES["prompt.md"]
        try:
            return path.read_text(encoding="UTF-8")
        except OSError as exc:
            raise WebsiteError(f"Gagal membaca prompt.md: {exc}") from exc

    def write_prompt(self, content: str) -> str:
        """Simpan isi prompt.md (dibuat bila belum ada) secara atomic."""
        if not isinstance(content, str):
            raise WebsiteError("Isi prompt.md harus berupa teks")
        if len(content) > MAX_PROMPT_CHARS:
            raise WebsiteError(
                f"Isi prompt.md terlalu panjang (maksimal {MAX_PROMPT_CHARS} karakter)"
            )
        _atomic_write_text(self.root / "prompt.md", content)
        return content

    def resolve_file(self, rel_path: str = "") -> Path | None:
        """Cari file website dengan aman; ``None`` jika tidak ada/di luar folder."""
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

    def export_zip(self) -> bytes:
        """Buat ZIP website saat ini; file wajib yang belum ada diisi template."""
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

    def import_zip(self, source: BinaryIO) -> dict:
        """Ekstrak ZIP website yang diunggah lalu ganti website lama."""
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
                if info.flag_bits & 0x1:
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
                        f"Tipe file tidak diizinkan di website: {info.filename!r} ({ext or 'tanpa ekstensi'})"
                    )
                entries.append((info, parts))

            if not entries:
                raise WebsiteError("ZIP kosong atau tidak berisi file website")
            if len(entries) > MAX_WEBSITE_FILES:
                raise WebsiteError(f"Jumlah file di ZIP melebihi batas {MAX_WEBSITE_FILES}")

            # Kalau semua file berada dalam satu folder induk (mis. website/),
            # buang folder itu supaya index.html berada di root website.
            if all(len(parts) >= 2 for _, parts in entries):
                first = entries[0][1][0]
                if all(parts[0] == first for _, parts in entries):
                    entries = [(info, parts[1:]) for info, parts in entries]

            names = {"/".join(parts) for _, parts in entries}
            if "index.html" not in names:
                raise WebsiteError("ZIP harus berisi index.html di bagian paling atas")

            self.root.parent.mkdir(parents=True, exist_ok=True)
            tmp_dir = Path(tempfile.mkdtemp(prefix=".website-", dir=self.root.parent))
            backup: Path | None = None
            backup_to_delete: Path | None = None
            try:
                total = 0
                for info, parts in entries:
                    if info.file_size > MAX_EXTRACTED_BYTES:
                        raise WebsiteError("Isi ZIP terlalu besar setelah diekstrak")
                    dest = tmp_dir.joinpath(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    # Pastikan hasil resolve tetap di dalam folder sementara.
                    try:
                        dest.resolve().relative_to(tmp_dir.resolve())
                    except ValueError as exc:
                        raise WebsiteError("Path file di luar folder website") from exc
                    with archive.open(info) as src, open(dest, "wb") as out:
                        while chunk := src.read(CHUNK_SIZE):
                            total += len(chunk)
                            if total > MAX_EXTRACTED_BYTES:
                                raise WebsiteError("Isi ZIP melebihi batas ukuran setelah diekstrak")
                            out.write(chunk)
                if self.root.exists():
                    backup = self.root.parent / f".website-old-{uuid4().hex}"
                    os.replace(self.root, backup)
                    backup_to_delete = backup
                try:
                    os.replace(tmp_dir, self.root)
                except OSError:
                    # Gagal memasang website baru: kembalikan website lama.
                    if backup is not None and backup.exists() and not self.root.exists():
                        os.replace(backup, self.root)
                        backup_to_delete = None
                    raise
                # Website baru sudah aktif; backup lama aman untuk dihapus.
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
        return self.info()
