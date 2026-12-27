"""Test website tampilan kustom: zip/unzip, backup, keamanan, dan penyajian file."""

from __future__ import annotations

import io
import json
import stat
import zipfile

import pytest
from fastapi.testclient import TestClient

import website as website_module
from api import create_app
from app import GiftService
from website import STARTER_FILES, WEBSITE_FILES, WebsiteStore


def _settings_path(tmp_path, **extra):
    path = tmp_path / "settings.json"
    data = {
        "username_tiktok": "tester",
        "file_katalog_gift": str(tmp_path / "gift_id.json"),
        "file_backup_gift": str(tmp_path / "backup.txt"),
        "file_aturan": str(tmp_path / "rules.json"),
        "folder_log": str(tmp_path / "logs"),
        "file_soundboard": str(tmp_path / "soundboard.json"),
        "folder_audio_soundboard": str(tmp_path / "soundboard"),
        "file_musik": str(tmp_path / "music.json"),
        "folder_audio_musik": str(tmp_path / "music"),
        "folder_web": str(tmp_path / "website"),
        "folder_backup_website": str(tmp_path / "website_backups"),
        "batas_perintah_per_detik": 1000,
        "minecraft_rcon": {"alamat": "127.0.0.1", "port": 25575, "kata_sandi": "x", "batas_waktu": 1},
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


def _upload(client, data: bytes, filename: str = "website.zip", name: str | None = None):
    form = {"name": name} if name is not None else None
    return client.post(
        "/api/website/unzip",
        files={"file": (filename, data, "application/zip")},
        data=form,
    )


def test_starter_zip_and_placeholder(client):
    info = client.get("/api/resources/website").json()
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

    # Browser langsung menampilkan dashboard aktif (fallback dashboard bawaan).
    assert "theme-toggle" in client.get("/").text
    assert "theme-toggle" in client.get("/hub/").text
    assert client.get("/hub/style.css").status_code == 404
    assert client.get("/static/styles.css").status_code == 200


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
    assert info["backup"] is None

    assert "Versi Baru" in client.get("/hub/").text
    assert "Versi Baru" in client.get("/preview").text
    assert "Versi Baru" in client.get("/preview/").text
    assert "site-history" not in client.get("/preview").text
    # /dashboard menampilkan dashboard user yang bisa diedit + tombol quit ke /.
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Versi Baru" in dash.text
    assert 'id="gift-quit-panel"' in dash.text
    assert 'href="/"' in dash.text
    assert "Quit ke Panel Utama" in dash.text
    assert "/panel/" not in dash.text
    assert client.get("/dashboard/style.css").text == files["style.css"]
    assert client.get("/dashboard/assets/logo.svg").status_code == 200
    assert client.get("/dashboard/tidak-ada.js").status_code == 404
    assert client.get("/preview/style.css").text == files["style.css"]
    assert client.get("/preview/logic.js").text == files["logic.js"]
    assert client.get("/preview/assets/logo.svg").status_code == 200
    assert client.get("/preview/tidak-ada.js").status_code == 404
    # Panel permanen di / memuat preview embedded dashboard user.
    root = client.get("/")
    assert root.status_code == 200
    assert 'id="site-preview"' in root.text
    assert 'src="/preview"' in root.text
    assert "panel/styles.css" in root.text
    assert "Versi Baru" not in root.text
    assert client.get("/hub/style.css").text == files["style.css"]
    assert client.get("/static/style.css").text == files["style.css"]
    assert client.get("/static/logic.js").text == files["logic.js"]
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


def test_unzip_backs_up_previous_dashboard(client, service, tmp_path):
    first = _zip_bytes({"index.html": "<h1>Versi Lama</h1>"})
    assert _upload(client, first).status_code == 200
    second = _zip_bytes({"index.html": "<h1>Versi Baru</h1>"})
    res = _upload(client, second)
    assert res.status_code == 200, res.text
    backup_path = res.json()["backup"]
    assert backup_path is not None
    backup = tmp_path / "website_backups"
    assert list(backup.glob("website-backup-*.zip"))
    with zipfile.ZipFile(backup_path) as zf:
        assert zf.read("index.html").decode() == "<h1>Versi Lama</h1>"
    assert "Versi Baru" in client.get("/hub/").text


def test_dashboard_history_activate_and_delete(client, tmp_path):
    payloads = {
        "A": _zip_bytes({"index.html": "<h1>Versi A</h1>"}),
        "B": _zip_bytes({"index.html": "<h1>Versi B</h1>"}),
        "C": _zip_bytes({"index.html": "<h1>Versi C</h1>"}),
    }
    for name in ("A", "B", "C"):
        res = _upload(client, payloads[name])
        assert res.status_code == 200, res.text
        assert res.json()["ready"] is True

    info = client.get("/api/resources/website").json()
    assert info["active_id"] == "active"
    dashboards = info["dashboards"]
    assert len(dashboards) == 3
    assert dashboards[0]["id"] == "active" and dashboards[0]["active"] is True
    assert info["history"] == dashboards[1:]
    assert all(item["active"] is False for item in info["history"])
    # Backup terbaru adalah B, lalu A.
    latest_b, oldest_a = info["history"]
    assert latest_b["created_at"] >= oldest_a["created_at"]
    assert latest_b["download_url"] == f"/api/website/zip?id={latest_b['id']}"
    assert latest_b["activate_action"] == "website.activate"

    # Dashboard lama bisa diunduh lewat endpoint ZIP yang sama.
    downloaded = client.get(f"/api/website/zip?id={latest_b['id']}")
    assert downloaded.status_code == 200
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as zf:
        assert zf.read("index.html").decode() == "<h1>Versi B</h1>"

    # Aktifkan kembali dashboard A; C masuk riwayat, A tidak dobel.
    restored = client.post("/api/actions/website.activate", json={"id": oldest_a["id"]})
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["activated"] == oldest_a["id"]
    assert body["backup"] is not None
    assert "Versi A" in client.get("/preview").text
    assert "Versi A" in client.get("/dashboard").text
    assert not (tmp_path / "website_backups" / f"{oldest_a['id']}.zip").exists()
    after = client.get("/api/resources/website").json()
    assert after["dashboards"][0]["active"] is True
    ids = [item["id"] for item in after["dashboards"]]
    assert oldest_a["id"] not in ids
    assert latest_b["id"] in ids
    assert len(after["dashboards"]) == 3

    # Hapus dashboard lama B; dashboard aktif tidak bisa dihapus.
    deleted = client.post("/api/actions/website.delete", json={"id": latest_b["id"]})
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": latest_b["id"]}
    assert len(client.get("/api/resources/website").json()["dashboards"]) == 2
    assert client.post("/api/actions/website.delete", json={"id": "active"}).status_code == 400
    assert client.post("/api/actions/website.delete", json={}).status_code == 400
    assert client.post("/api/actions/website.activate", json={}).status_code == 400
    assert client.post("/api/actions/website.activate", json={"id": "active"}).status_code == 400


def test_dashboard_custom_names_rename_and_activation(client):
    a = _zip_bytes({"index.html": "<h1>Versi A</h1>"})
    b = _zip_bytes({"index.html": "<h1>Versi B</h1>"})
    assert _upload(client, a, name="Tema A").status_code == 200
    info = client.get("/api/resources/website").json()
    assert info["dashboards"][0]["name"] == "Tema A"
    assert info["dashboards"][0]["label"] == "Tema A"

    assert _upload(client, b, name="  Tema   B  ").status_code == 200
    info = client.get("/api/resources/website").json()
    assert info["dashboards"][0]["name"] == "Tema B"
    assert len(info["history"]) == 1
    old_a = info["history"][0]
    assert old_a["name"] == "Tema A"

    renamed = client.post(
        "/api/actions/website.rename", json={"id": "active", "name": "Tema B Baru"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Tema B Baru"
    renamed_old = client.post(
        "/api/actions/website.rename", json={"id": old_a["id"], "name": "Tema A Lama"}
    )
    assert renamed_old.status_code == 200
    assert renamed_old.json()["name"] == "Tema A Lama"
    assert renamed_old.json()["dashboard"]["id"] == old_a["id"]

    # Aktifkan A: nama kustomnya ikut pindah ke dashboard aktif, dan B masuk
    # riwayat dengan nama kustom yang sedang dipakai sebelumnya.
    activated = client.post("/api/actions/website.activate", json={"id": old_a["id"]})
    assert activated.status_code == 200, activated.text
    info = client.get("/api/resources/website").json()
    assert info["dashboards"][0]["name"] == "Tema A Lama"
    history_b = info["history"][0]
    assert history_b["name"] == "Tema B Baru"

    # Nama kosong mengembalikan label bawaan.
    reset = client.post("/api/actions/website.rename", json={"id": "active", "name": "   "})
    assert reset.status_code == 200
    assert reset.json()["name"] == "Dashboard Aktif"
    assert client.get("/api/resources/website").json()["dashboards"][0]["name"] == "Dashboard Aktif"

    # Validasi nama & field.
    assert client.post("/api/actions/website.rename", json={"id": "active"}).status_code == 400
    assert client.post("/api/actions/website.rename", json={"name": "X"}).status_code == 400
    assert client.post("/api/actions/website.rename", json={"id": "active", "name": "x" * 81}).status_code == 400
    assert client.post("/api/actions/website.rename", json={"id": "tidak-ada", "name": "X"}).status_code == 400
    assert _upload(client, a, name="x" * 81).status_code == 400
    after_bad = client.get("/api/resources/website").json()
    assert after_bad["dashboards"][0]["name"] == "Dashboard Aktif"
    assert "Versi A" in client.get("/preview").text


def test_panel_stays_available_when_active_dashboard_has_no_history_ui(client):
    # Dashboard lama tanpa fitur riwayat tetap tampil di preview ...
    old = _zip_bytes({
        "index.html": "<!doctype html><html><body><h1>Dashboard Lama Tanpa Riwayat</h1></body></html>",
        "style.css": "h1 { color: gray; }",
    })
    assert _upload(client, old).status_code == 200
    assert "Dashboard Lama Tanpa Riwayat" in client.get("/preview").text
    assert "site-history" not in client.get("/preview").text

    # /dashboard tetap dashboard user yang bisa diedit, dengan tombol quit ke /.
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Dashboard Lama Tanpa Riwayat" in dash.text
    assert "site-history" not in dash.text
    assert 'id="gift-quit-panel"' in dash.text
    assert 'href="/"' in dash.text
    assert client.get("/dashboard/style.css").text == "h1 { color: gray; }"

    # ... tetapi panel utama permanen di / tetap punya riwayat, kontrol ganti
    # dashboard, dan preview embedded — tidak ikut terganti dashboard user.
    panel = client.get("/")
    assert panel.status_code == 200
    assert "site-history" in panel.text
    assert "Riwayat dashboard" in panel.text
    assert 'id="site-preview"' in panel.text
    assert "panel/styles.css" in panel.text
    assert "Dashboard Lama Tanpa Riwayat" not in panel.text
    assert client.get("/panel/logic.js").status_code == 200


def test_dashboard_set_primary(client):
    a = _zip_bytes({"index.html": "<h1>Versi Primary A</h1>"})
    b = _zip_bytes({"index.html": "<h1>Versi Primary B</h1>"})
    assert _upload(client, a, name="A").status_code == 200
    assert _upload(client, b, name="B").status_code == 200

    info = client.get("/api/resources/website").json()
    assert info["primary_id"] == "active"
    assert info["dashboards"][0]["primary"] is True
    assert info["history"][0]["primary"] is False
    assert info["history"][0]["primary_action"] == "website.set_primary"
    old_a = info["history"][0]
    history_count = len(info["history"])

    # Set dashboard lama sebagai primary: tampil di / dan dashboard B masuk riwayat.
    res = client.post("/api/actions/website.set_primary", json={"id": old_a["id"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["activated"] == old_a["id"]
    assert body["primary_id"] == "active"
    assert body["dashboards"][0]["id"] == "active"
    assert body["dashboards"][0]["primary"] is True
    assert body["dashboards"][0]["name"] == "A"
    assert all(item["primary"] is False for item in body["history"])
    assert len(body["history"]) == history_count
    assert "Versi Primary A" in client.get("/preview").text
    assert "Versi Primary A" in client.get("/dashboard").text
    old_b_zip = client.get("/api/website/zip?id=" + body["history"][0]["id"])
    assert old_b_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(old_b_zip.content)) as zf:
        assert zf.read("index.html").decode() == "<h1>Versi Primary B</h1>"

    # Set primary ke dashboard yang sudah aktif = no-op yang aman.
    again = client.post("/api/actions/website.set_primary", json={"id": "active"})
    assert again.status_code == 200
    assert again.json()["activated"] == "active"
    assert again.json()["backup"] is None
    assert len(again.json()["history"]) == history_count
    assert len(client.get("/api/resources/website").json()["history"]) == history_count

    assert client.post("/api/actions/website.set_primary", json={}).status_code == 400
    assert client.post("/api/actions/website.set_primary", json={"id": "tidak-ada"}).status_code == 400
    assert client.post("/api/actions/website.set_primary", json={"id": "../x"}).status_code == 400


def test_dashboard_history_rejects_unsafe_ids(client):
    for bad_id in ("../settings.json", "website-backup-../x", "/etc/passwd", "other-backup-1", "active"):
        assert client.post("/api/actions/website.activate", json={"id": bad_id}).status_code == 400
        assert client.post("/api/actions/website.delete", json={"id": bad_id}).status_code == 400
    assert client.get("/api/website/zip?id=../settings.json").status_code == 400
    assert client.get("/api/website/zip?id=active").status_code == 200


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
    assert client.get("/api/resources/website").json()["ready"] is False
    assert "theme-toggle" in client.get("/").text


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
    assert tc.get("/api/resources/website").status_code == 401
    assert tc.get("/api/website/zip").status_code == 401
    assert _upload(tc, _zip_bytes({"index.html": "<h1>x</h1>"})).status_code == 401
    headers = {"X-API-Token": "rahasia"}
    assert tc.get("/api/resources/website", headers=headers).status_code == 200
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
    service.update_settings({"folder_web": str(other)})
    assert "Website Lain" in client.get("/hub/").text


def test_prompt_get_put_and_included_in_zip(client):
    initial = client.get("/api/resources/website_prompt")
    assert initial.status_code == 200
    assert initial.json()["content"] == STARTER_FILES["prompt.md"]

    content = "# Prompt Baru\nUbah tema jadi biru neon dan tambah kartu harga."
    saved = client.post("/api/actions/website.save_prompt", json={"content": content})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"content": content}
    assert client.get("/api/resources/website_prompt").json()["content"] == content
    # Menyimpan prompt saja belum mengaktifkan website (index.html belum ada).
    assert client.get("/api/resources/website").json()["ready"] is False
    assert "theme-toggle" in client.get("/").text

    # ZIP yang diunduh memakai isi prompt.md terbaru.
    exported = client.get("/api/website/zip")
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        assert zf.read("prompt.md").decode() == content
        assert set(zf.namelist()) == set(WEBSITE_FILES)

    # Setelah ZIP itu di-unzip, prompt tetap sama dan website aktif.
    uploaded = _upload(client, exported.content)
    assert uploaded.status_code == 200, uploaded.text
    assert client.get("/api/resources/website").json()["ready"] is True
    assert client.get("/api/resources/website_prompt").json()["content"] == content
    assert "<title>Moon Gift Website</title>" in client.get("/hub/").text


def test_prompt_upload_overrides_text_and_rejects_too_long(client, monkeypatch):
    files = {
        "index.html": "<h1>Halo</h1>",
        "style.css": "h1{}",
        "logic.js": "// js",
        "prompt.md": "# Dari ZIP\nPrompt ini menimpa isi lama.",
    }
    assert _upload(client, _zip_bytes(files)).status_code == 200
    assert "Dari ZIP" in client.get("/api/resources/website_prompt").json()["content"]

    monkeypatch.setattr(website_module, "MAX_PROMPT_CHARS", 10)
    too_long = client.post("/api/actions/website.save_prompt", json={"content": "x" * 11})
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "website_error"
    assert "terlalu panjang" in too_long.json()["error"]["message"].lower()
    # Isi lama tidak berubah kalau penyimpanan ditolak.
    assert "Dari ZIP" in client.get("/api/resources/website_prompt").json()["content"]


def test_prompt_endpoints_require_token(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "rahasia"
    tc = TestClient(create_app(service))
    assert tc.get("/api/resources/website_prompt").status_code == 401
    assert tc.post("/api/actions/website.save_prompt", json={"content": "x"}).status_code == 401
    headers = {"X-API-Token": "rahasia"}
    assert tc.get("/api/resources/website_prompt", headers=headers).status_code == 200
    saved = tc.post(
        "/api/actions/website.save_prompt", headers=headers, json={"content": "# Token"}
    )
    assert saved.status_code == 200 and saved.json()["content"] == "# Token"
