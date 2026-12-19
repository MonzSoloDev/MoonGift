"""Test website tampilan ``/hub/``: zip/unzip, keamanan, dan penyajian file."""

from __future__ import annotations

import io
import json
import stat
import zipfile

import pytest
from fastapi.testclient import TestClient

from moon_gift import website as website_module
from moon_gift.api import create_app
from moon_gift.app import GiftService
from moon_gift.website import STARTER_FILES, WEBSITE_FILES, WebsiteStore


def _settings_path(tmp_path, **extra):
    path = tmp_path / "settings.json"
    data = {
        "tiktok_username": "tester",
        "gift_id_pathfile": str(tmp_path / "gift_id.json"),
        "gift_id_pathfile_backup": str(tmp_path / "backup.txt"),
        "rules_pathfile": str(tmp_path / "rules.json"),
        "log_dir": str(tmp_path / "logs"),
        "soundboard_pathfile": str(tmp_path / "soundboard.json"),
        "soundboard_media_dir": str(tmp_path / "soundboard"),
        "music_pathfile": str(tmp_path / "music.json"),
        "music_media_dir": str(tmp_path / "music"),
        "plugins_dir": str(tmp_path / "plugins"),
        "plugin_state_pathfile": str(tmp_path / "plugins.json"),
        "website_dir": str(tmp_path / "website"),
        "rate_limit_per_second": 1000,
        "rcon": {"host": "127.0.0.1", "port": 25575, "password": "x", "timeout": 1},
        **extra,
    }
    path.write_text(json.dumps(data), encoding="UTF-8")
    (tmp_path / "gift_id.json").write_text('{"Heart Me": 7934}', encoding="UTF-8")
    (tmp_path / "backup.txt").write_text("[7934] -> Heart Me -> (DIAMOND: 1)\n", encoding="UTF-8")
    return path


@pytest.fixture
def service(tmp_path):
    return GiftService(_settings_path(tmp_path), dry_run=True)


@pytest.fixture
def client(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = None
    return TestClient(create_app(service))


def _zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _upload(client, data: bytes, filename: str = "website.zip"):
    return client.post(
        "/api/website/unzip",
        files={"file": (filename, data, "application/zip")},
    )


def test_starter_zip_and_placeholder(client):
    info = client.get("/api/website").json()
    assert info["ready"] is False
    assert info["files"] == []
    assert info["required_files"] == list(WEBSITE_FILES)
    assert set(WEBSITE_FILES) == {"index.html", "style.css", "logic.js", "prompt.md"}

    res = client.get("/api/website/zip")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/zip")
    assert "moon-gift-website.zip" in res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert set(zf.namelist()) == set(WEBSITE_FILES)
        assert zf.read("index.html").decode() == STARTER_FILES["index.html"]
        assert 'href="style.css"' in STARTER_FILES["index.html"]
        assert 'src="logic.js"' in STARTER_FILES["index.html"]
        assert "prompt" in STARTER_FILES["prompt.md"].lower()

    # Sebelum di-unzip, /hub/ tetap placeholder dan aset tidak tersedia.
    index = client.get("/hub/")
    assert index.status_code == 200
    assert "websitenya belum gw buat" in index.text
    assert client.get("/hub/style.css").status_code == 404


def test_unzip_site_then_serve_and_export(client):
    files = {
        "index.html": '<link rel="stylesheet" href="style.css"><h1>Versi Baru</h1><script src="logic.js"></script>',
        "style.css": "body { color: tomato; }",
        "logic.js": "console.log('versi baru');",
        "prompt.md": "# Prompt versi baru",
        "assets/logo.svg": "<svg xmlns='http://www.w3.org/2000/svg'></svg>",
    }
    res = _upload(client, _zip_bytes(files))
    assert res.status_code == 200, res.text
    info = res.json()
    assert info["ready"] is True
    assert set(info["files"]) == set(files)

    assert "Versi Baru" in client.get("/hub/").text
    assert client.get("/hub/style.css").text == files["style.css"]
    assert client.get("/hub/logic.js").text == files["logic.js"]
    assert client.get("/hub/prompt.md").text == files["prompt.md"]
    assert client.get("/hub/assets/logo.svg").status_code == 200
    assert client.get("/hub/tidak-ada.js").status_code == 404

    exported = client.get("/api/website/zip")
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        assert zf.read("index.html").decode() == files["index.html"]
        assert zf.read("style.css").decode() == files["style.css"]
        assert zf.read("logic.js").decode() == files["logic.js"]
        assert zf.read("prompt.md").decode() == files["prompt.md"]
        assert zf.read("assets/logo.svg").decode() == files["assets/logo.svg"]


def test_unzip_strips_single_top_folder_and_ignores_junk(client):
    data = _zip_bytes({
        "website/index.html": "<h1>Dalam Folder</h1>",
        "website/style.css": "h1 { color: gold; }",
        "website/logic.js": "// ok",
        "website/prompt.md": "# ok",
        "__MACOSX/website/._index.html": "junk",
        "website/.DS_Store": "junk",
    })
    res = _upload(client, data)
    assert res.status_code == 200, res.text
    files = set(res.json()["files"])
    assert {"index.html", "style.css", "logic.js", "prompt.md"} <= files
    assert not any(name.startswith(("website/", "__MACOSX")) for name in files)
    assert "Dalam Folder" in client.get("/hub/").text


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"style.css": "body{}"}, "index.html"),
        ({"index.html": "<h1>x</h1>", "shell.py": "print(1)"}, "Tipe file"),
        ({"index.html": "<h1>x</h1>", "../evil.txt": "evil"}, "tidak aman"),
        ({"index.html": "<h1>x</h1>", "/etc/passwd.txt": "evil"}, "absolut"),
    ],
)
def test_unzip_rejects_unsafe_or_incomplete_zip(client, tmp_path, files, expected):
    res = _upload(client, _zip_bytes(files))
    assert res.status_code == 400
    payload = res.json()
    assert payload["error"]["code"] == "website_error"
    assert expected.lower() in payload["error"]["message"].lower()
    assert not (tmp_path / "evil.txt").exists()
    assert client.get("/api/website").json()["ready"] is False
    assert "websitenya belum gw buat" in client.get("/hub/").text


def test_unzip_rejects_non_zip_and_symlink(client, tmp_path):
    bad = _upload(client, b"bukan zip")
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "website_error"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("index.html", "<h1>ok</h1>")
        link = zipfile.ZipInfo("link.txt")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
    res = _upload(client, buf.getvalue())
    assert res.status_code == 400
    assert "symlink" in res.json()["error"]["message"].lower()
    assert not (tmp_path / "website").exists()


def test_unzip_size_limit_and_failed_upload_keeps_old_site(client, tmp_path, monkeypatch):
    good = _zip_bytes({"index.html": "<h1>Website Lama</h1>"})
    assert _upload(client, good).status_code == 200

    # ZIP rusak / berbahaya tidak boleh menghapus website lama yang sudah aktif.
    bad = _upload(client, _zip_bytes({"index.html": "<h1>Baru</h1>", "evil.py": "x"}))
    assert bad.status_code == 400
    assert "Website Lama" in client.get("/hub/").text

    monkeypatch.setattr(website_module, "MAX_ZIP_BYTES", 10)
    too_big = _upload(client, good)
    assert too_big.status_code == 400
    assert "melebihi batas" in too_big.json()["error"]["message"].lower()
    assert "Website Lama" in client.get("/hub/").text


def test_website_endpoints_require_token(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "rahasia"
    tc = TestClient(create_app(service))
    assert tc.get("/api/website").status_code == 401
    assert tc.get("/api/website/zip").status_code == 401
    assert _upload(tc, _zip_bytes({"index.html": "<h1>x</h1>"})).status_code == 401
    headers = {"X-API-Token": "rahasia"}
    assert tc.get("/api/website", headers=headers).status_code == 200
    downloaded = tc.get("/api/website/zip", headers=headers)
    assert downloaded.status_code == 200
    uploaded = tc.post(
        "/api/website/unzip",
        headers=headers,
        files={"file": ("site.zip", downloaded.content, "application/zip")},
    )
    assert uploaded.status_code == 200
    # /hub/ tetap bisa diakses publik tanpa token (hanya website statis).
    assert tc.get("/hub/").status_code == 200


def test_website_store_direct_and_export_fills_missing_template(tmp_path):
    store = WebsiteStore(tmp_path / "site")
    assert store.ready is False
    info = store.import_zip(io.BytesIO(_zip_bytes({"index.html": "<h1>Hanya Index</h1>"})))
    assert info["files"] == ["index.html"]
    with zipfile.ZipFile(io.BytesIO(store.export_zip())) as zf:
        assert set(zf.namelist()) == set(WEBSITE_FILES)
        assert zf.read("index.html").decode() == "<h1>Hanya Index</h1>"
        assert zf.read("style.css").decode() == STARTER_FILES["style.css"]
    # Path traversal di resolve_file ditolak.
    assert store.resolve_file("../settings.json") is None
    assert store.resolve_file("index.html") is not None


def test_website_dir_setting_can_change(service, client, tmp_path):
    other = tmp_path / "website_lain"
    other.mkdir()
    (other / "index.html").write_text("<h1>Website Lain</h1>", encoding="UTF-8")
    service.update_settings({"website_dir": str(other)})
    assert "Website Lain" in client.get("/hub/").text


def test_prompt_get_put_and_included_in_zip(client):
    initial = client.get("/api/website/prompt")
    assert initial.status_code == 200
    assert initial.json()["content"] == STARTER_FILES["prompt.md"]

    content = "# Prompt Baru\nUbah tema jadi biru neon dan tambah kartu harga."
    saved = client.put("/api/website/prompt", json={"content": content})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"content": content}
    assert client.get("/api/website/prompt").json()["content"] == content
    # Menyimpan prompt saja belum mengaktifkan website (index.html belum ada).
    assert client.get("/api/website").json()["ready"] is False
    assert "websitenya belum gw buat" in client.get("/hub/").text

    # ZIP yang diunduh memakai isi prompt.md terbaru.
    exported = client.get("/api/website/zip")
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        assert zf.read("prompt.md").decode() == content
        assert set(zf.namelist()) == set(WEBSITE_FILES)

    # Setelah ZIP itu di-unzip, prompt tetap sama dan website aktif.
    uploaded = _upload(client, exported.content)
    assert uploaded.status_code == 200, uploaded.text
    assert client.get("/api/website").json()["ready"] is True
    assert client.get("/api/website/prompt").json()["content"] == content
    assert "<title>Moon Gift Website</title>" in client.get("/hub/").text


def test_prompt_upload_overrides_text_and_rejects_too_long(client, monkeypatch):
    files = {
        "index.html": "<h1>Halo</h1>",
        "style.css": "h1{}",
        "logic.js": "// js",
        "prompt.md": "# Dari ZIP\nPrompt ini menimpa isi lama.",
    }
    assert _upload(client, _zip_bytes(files)).status_code == 200
    assert "Dari ZIP" in client.get("/api/website/prompt").json()["content"]

    monkeypatch.setattr(website_module, "MAX_PROMPT_CHARS", 10)
    too_long = client.put("/api/website/prompt", json={"content": "x" * 11})
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "website_error"
    assert "terlalu panjang" in too_long.json()["error"]["message"].lower()
    # Isi lama tidak berubah kalau penyimpanan ditolak.
    assert "Dari ZIP" in client.get("/api/website/prompt").json()["content"]


def test_prompt_endpoints_require_token(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "rahasia"
    tc = TestClient(create_app(service))
    assert tc.get("/api/website/prompt").status_code == 401
    assert tc.put("/api/website/prompt", json={"content": "x"}).status_code == 401
    headers = {"X-API-Token": "rahasia"}
    assert tc.get("/api/website/prompt", headers=headers).status_code == 200
    saved = tc.put("/api/website/prompt", headers=headers, json={"content": "# Token"})
    assert saved.status_code == 200 and saved.json()["content"] == "# Token"
