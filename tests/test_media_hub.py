"""Test fitur upload audio (MP3 lagu/soundboard) dan Plugin Hub website statis."""

from __future__ import annotations

import asyncio
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from moon_gift.api import create_app
from moon_gift.app import GiftService
from moon_gift.errors import MediaError, PluginError
from moon_gift.plugin_market import MAX_PLUGIN_BYTES, PluginMarket
from moon_gift.soundboard import SoundEntry

PROJECT_ROOT = Path(__file__).resolve().parents[1]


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
        "plugin_hub_dir": str(PROJECT_ROOT / "plugin_hub_site"),
        "plugin_hub_url": "http://127.0.0.1:8000/hub",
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


class _LocalSite:
    """Website statis lokal (ThreadingHTTPServer) berisi katalog + plugin."""

    def __init__(self, directory: Path):
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        handler = partial(QuietHandler, directory=str(directory))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _write_site(site: Path) -> None:
    (site / "plugins").mkdir(parents=True, exist_ok=True)
    (site / "catalog.json").write_text(
        json.dumps({
            "items": [
                {
                    "id": "demo_plugin",
                    "name": "Demo Plugin",
                    "version": "1.2.3",
                    "description": "Plugin demo untuk test",
                    "hooks": ["on_load", "on_gift"],
                    "file": "plugins/demo_plugin.py",
                }
            ]
        }),
        encoding="UTF-8",
    )
    (site / "plugins" / "demo_plugin.py").write_text(
        'NAME = "Demo Plugin"\nVERSION = "1.2.3"\nDESCRIPTION = "demo"\n'
        "def on_load(ctx): ctx.log('demo loaded')\n",
        encoding="UTF-8",
    )


# --- upload file audio music -------------------------------------------------
def test_music_upload_play_download_and_cleanup(client, service, tmp_path):
    res = client.post(
        "/api/music/tracks/upload",
        data={"label": "Lagu HP", "description": "dari hp", "id": "lagu_hp"},
        files={"file": ("lagu.mp3", b"ID3-FAKE-MP3-DATA", "audio/mpeg")},
    )
    assert res.status_code == 200, res.text
    track = res.json()
    assert track["id"] == "lagu_hp"
    assert track["label"] == "Lagu HP"
    assert track["sound"] is None
    assert track["file"].endswith(".mp3")
    assert track["audio_url"] == "/api/music/tracks/lagu_hp/audio"
    stored = tmp_path / "music" / track["file"]
    assert stored.read_bytes() == b"ID3-FAKE-MP3-DATA"

    audio = client.get("/api/music/tracks/lagu_hp/audio")
    assert audio.status_code == 200
    assert audio.content == b"ID3-FAKE-MP3-DATA"
    assert audio.headers["content-type"].startswith("audio/mpeg")

    played = client.post("/api/music/play", json={"track": "lagu_hp"})
    assert played.status_code == 200
    payload = played.json()
    assert payload["status"] == "browser"
    assert payload["audio_url"] == "/api/music/tracks/lagu_hp/audio"
    assert payload["play_id"]
    assert "command" not in payload
    events = [e for e in service.bus.recent() if e["type"] == "music_changed"]
    assert events[-1]["data"]["action"] == "play"
    assert events[-1]["data"]["audio_url"] == "/api/music/tracks/lagu_hp/audio"

    stopped = client.post("/api/music/stop", json={})
    assert stopped.json()["status"] == "browser"
    assert service.music.current is None

    # Ganti file audio: file lama dihapus, file baru tersimpan.
    replaced = client.put(
        "/api/music/tracks/lagu_hp/audio",
        files={"file": ("baru.wav", b"RIFF-WAV-BARU", "audio/wav")},
    )
    assert replaced.status_code == 200, replaced.text
    new_track = replaced.json()
    assert new_track["file"].endswith(".wav")
    assert not stored.exists()
    new_stored = tmp_path / "music" / new_track["file"]
    assert new_stored.read_bytes() == b"RIFF-WAV-BARU"
    assert client.get("/api/music/tracks/lagu_hp/audio").content == b"RIFF-WAV-BARU"

    # Hapus trek ikut menghapus file di disk.
    assert client.delete("/api/music/tracks/lagu_hp").status_code == 200
    assert not new_stored.exists()
    assert client.get("/api/music/tracks/lagu_hp/audio").status_code == 404


def test_music_upload_rejects_bad_extension_and_missing_file(client, tmp_path):
    bad = client.post(
        "/api/music/tracks/upload",
        data={"label": "Bukan Audio"},
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "media_error"
    assert not list((tmp_path / "music").glob("*")) if (tmp_path / "music").exists() else True

    missing = client.get("/api/music/tracks/tidak_ada/audio")
    assert missing.status_code == 404

    empty = client.post(
        "/api/music/tracks/upload",
        data={"label": "Kosong"},
        files={"file": ("kosong.mp3", b"", "audio/mpeg")},
    )
    assert empty.status_code == 400
    assert "kosong" in empty.json()["error"]["message"].lower()


# --- upload file audio soundboard --------------------------------------------
def test_soundboard_upload_play_and_api(client, service, tmp_path):
    res = client.post(
        "/api/soundboard/upload",
        data={"name": "Soundboard HP", "volume": "0.5", "pitch": "1.2", "gift_name": "Heart Me"},
        files={"file": ("soundboard.mp3", b"FAKE-SOUNDBOARD-MP3", "audio/mpeg")},
    )
    assert res.status_code == 200, res.text
    entry = res.json()
    entry_id = entry["id"]
    assert entry["name"] == "Soundboard HP"
    assert entry["sound"] is None
    assert entry["file"].endswith(".mp3")
    assert entry["audio_url"] == f"/api/soundboard/{entry_id}/audio"
    assert entry["gift_name"] == "Heart Me"
    stored = tmp_path / "soundboard" / entry["file"]
    assert stored.read_bytes() == b"FAKE-SOUNDBOARD-MP3"

    audio = client.get(f"/api/soundboard/{entry_id}/audio")
    assert audio.status_code == 200
    assert audio.content == b"FAKE-SOUNDBOARD-MP3"

    played = client.post(f"/api/soundboard/{entry_id}/play")
    assert played.status_code == 200, played.text
    payload = played.json()
    assert payload["status"] == "browser"
    assert payload["play_id"]
    assert payload["audio_url"] == f"/api/soundboard/{entry_id}/audio"
    assert "command" not in payload
    events = [e for e in service.bus.recent() if e["type"] == "soundboard_played"]
    assert events[-1]["data"]["play_id"] == payload["play_id"]
    assert events[-1]["data"]["source"] == "manual"

    # Update metadata tetap boleh; update field file ditolak.
    updated = client.put(f"/api/soundboard/{entry_id}", json={"pitch": 1.7})
    assert updated.status_code == 200
    assert updated.json()["pitch"] == 1.7
    assert client.put(f"/api/soundboard/{entry_id}", json={"file": "../x.mp3"}).status_code == 400

    listed = client.get("/api/soundboard").json()
    assert listed[0]["audio_url"] == f"/api/soundboard/{entry_id}/audio"

    replaced = client.put(
        f"/api/soundboard/{entry_id}/audio",
        files={"file": ("baru.ogg", b"OGG-DATA", "audio/ogg")},
    )
    assert replaced.status_code == 200
    assert replaced.json()["file"].endswith(".ogg")
    assert not stored.exists()
    new_stored = tmp_path / "soundboard" / replaced.json()["file"]
    assert new_stored.exists()

    assert client.delete(f"/api/soundboard/{entry_id}").status_code == 200
    assert not new_stored.exists()
    assert client.get(f"/api/soundboard/{entry_id}/audio").status_code == 404


def test_soundboard_gift_triggers_file_event(service):
    created = service.soundboard_create_file(
        name="Jumpscare",
        filename="soundboard.mp3",
        fileobj=__import__("io").BytesIO(b"MP3-SFX"),
        gift_name="Heart Me",
        volume=0.8,
        pitch=1.0,
    )
    result = asyncio.run(service.simulate("Heart Me", quantity=1, username="alice"))
    assert result.status == "browser"
    assert result.results[0].status == "browser"
    events = [e for e in service.bus.recent() if e["type"] == "soundboard_played"]
    assert len(events) == 1
    data = events[0]["data"]
    assert data["id"] == created["id"]
    assert data["audio_url"] == f"/api/soundboard/{created['id']}/audio"
    assert data["source"] == "gift"
    assert data["gift_name"] == "Heart Me"
    assert data["username"] == "alice"
    assert data["play_id"]


def test_soundboard_gift_mixes_sound_and_file_entries(service):
    service.soundboard_create_entry(
        SoundEntry(name="Bell", sound="block.note_block.bell", gift_name="Heart Me")
    )
    service.soundboard_create_file(
        name="Jumpscare",
        filename="soundboard.mp3",
        fileobj=__import__("io").BytesIO(b"MP3-SFX"),
        gift_name="Heart Me",
    )
    result = asyncio.run(service.simulate("Heart Me", quantity=1, username="alice"))
    assert result.status == "dry_run"
    commands = [item.command for item in result.results if item.command and item.status != "browser"]
    assert commands == ["playsound minecraft:block.note_block.bell master @p 1 1"]
    assert any(item.status == "browser" for item in result.results)
    assert any(e["type"] == "soundboard_played" for e in service.bus.recent())


# --- token query untuk <audio> ----------------------------------------------
def test_audio_endpoint_accepts_token_query(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "rahasia"
    tc = TestClient(create_app(service))
    uploaded = tc.post(
        "/api/music/tracks/upload",
        headers={"X-API-Token": "rahasia"},
        data={"label": "Lagu Token", "id": "lagu_token"},
        files={"file": ("lagu.mp3", b"MP3-TOKEN", "audio/mpeg")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert tc.get("/api/music/tracks/lagu_token/audio").status_code == 401
    ok = tc.get("/api/music/tracks/lagu_token/audio?token=rahasia")
    assert ok.status_code == 200 and ok.content == b"MP3-TOKEN"
    wrong = tc.get("/api/music/tracks/lagu_token/audio?token=salah")
    assert wrong.status_code == 401


# --- website statis Plugin Hub lokal -----------------------------------------
def test_hub_site_routes(client):
    redirect = client.get("/hub", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/hub/"
    index = client.get("/hub/")
    assert index.status_code == 200
    assert "text/html" in index.headers["content-type"]
    assert "Moon Gift Plugin Hub" in index.text
    catalog = client.get("/hub/catalog.json")
    assert catalog.status_code == 200
    items = catalog.json()["items"]
    assert {item["id"] for item in items} >= {"gift_announcer", "welcome_chat", "heart_sound"}
    for item in items:
        plugin = client.get(f"/hub/{item['file']}")
        assert plugin.status_code == 200
        assert "NAME" in plugin.text
    assert client.get("/hub/plugins/tidak_ada.py").status_code == 404
    traversal = client.get("/hub/%2e%2e/%2e%2e/README.md")
    assert traversal.status_code == 404
    assert "Moon Gift" not in traversal.text or traversal.status_code == 404


def test_plugin_hub_api_and_install_real_http(service, client, tmp_path, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = None
    site = tmp_path / "site"
    _write_site(site)
    plugins_dir = tmp_path / "installed_plugins"
    with _LocalSite(site) as server:
        service.update_settings({
            "plugin_hub_url": server.base_url,
            "plugins_dir": str(plugins_dir),
        })
        res = client.get("/api/plugin-hub")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["url"] == server.base_url
        assert data["items"][0]["id"] == "demo_plugin"
        assert data["items"][0]["installed"] is False
        assert data["items"][0]["download_url"] == f"{server.base_url}/plugins/demo_plugin.py"

        installed = client.post("/api/plugin-hub/demo_plugin/install", json={})
        assert installed.status_code == 200, installed.text
        info = installed.json()
        assert info["id"] == "demo_plugin"
        assert info["loaded"] is True and info["enabled"] is True
        assert (plugins_dir / "demo_plugin.py").exists()
        assert info["source"].endswith("/plugins/demo_plugin.py")

        listed = client.get("/api/plugin-hub").json()["items"][0]
        assert listed["installed"] is True and listed["loaded"] is True

        again = client.post("/api/plugin-hub/demo_plugin/install", json={})
        assert again.status_code == 400
        assert again.json()["error"]["code"] == "plugin_error"

        overwrite = client.post("/api/plugin-hub/demo_plugin/install", json={"overwrite": True})
        assert overwrite.status_code == 200

        unknown = client.post("/api/plugin-hub/tidak_ada/install", json={})
        assert unknown.status_code == 400

        # Matikan plugin lalu install ulang: status nonaktif dipertahankan.
        assert client.post("/api/plugins/demo_plugin/disable").status_code == 200
        again_off = client.post("/api/plugin-hub/demo_plugin/install", json={"overwrite": True})
        assert again_off.status_code == 200
        assert again_off.json()["enabled"] is False


def test_plugin_hub_unreachable_reports_error(service, client):
    service.update_settings({"plugin_hub_url": "http://127.0.0.1:1"})
    res = client.get("/api/plugin-hub")
    assert res.status_code == 502
    payload = res.json()
    assert payload["items"] == []
    assert payload["error"]["code"] == "plugin_error"


def test_plugin_market_validates_catalog_and_files(tmp_path):
    def make_transport(catalog_items, files_by_path):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("catalog.json"):
                return httpx.Response(200, json={"items": catalog_items})
            body = files_by_path.get(request.url.path, b"")
            return httpx.Response(200, content=body)
        return httpx.MockTransport(handler)

    base = "http://hub.test"
    market = PluginMarket(base, tmp_path / "plugins")

    # Path traversal di katalog ditolak.
    bad_path = make_transport([{"id": "evil", "file": "../evil.py"}], {})
    with pytest.raises(PluginError):
        market.fetch_catalog(transport=bad_path)

    # URL absolut ke host lain ditolak.
    bad_host = make_transport([{"id": "evil", "file": "https://evil.test/x.py"}], {})
    with pytest.raises(PluginError):
        market.fetch_catalog(transport=bad_host)

    # Bukan .py ditolak.
    bad_ext = make_transport([{"id": "evil", "file": "plugins/evil.exe"}], {})
    with pytest.raises(PluginError):
        market.fetch_catalog(transport=bad_ext)

    # Terlalu besar ditolak.
    big = make_transport(
        [{"id": "big", "file": "plugins/big.py"}],
        {"/plugins/big.py": b"#" * (MAX_PLUGIN_BYTES + 1)},
    )
    with pytest.raises(PluginError):
        market.install("big", transport=big)

    # Syntax error ditolak dan file tidak ditulis.
    broken = make_transport(
        [{"id": "broken", "file": "plugins/broken.py"}],
        {"/plugins/broken.py": b"def broken(:\n"},
    )
    with pytest.raises(PluginError):
        market.install("broken", transport=broken)
    assert not (tmp_path / "plugins" / "broken.py").exists()

    # Sukses + overwrite.
    good_catalog = [{"id": "good", "name": "Good", "version": "1.0.0", "file": "plugins/good.py"}]
    good = make_transport(good_catalog, {"/plugins/good.py": b'NAME = "Good"\nVERSION = "1.0.0"\n'})
    result = market.install("good", transport=good)
    assert Path(result["path"]).exists()
    with pytest.raises(PluginError):
        market.install("good", transport=good)
    assert market.install("good", overwrite=True, transport=good)["id"] == "good"


def test_music_media_helper_rejects_unsafe_names(tmp_path):
    from moon_gift.media import safe_media_path, save_audio

    with pytest.raises(MediaError):
        save_audio(tmp_path, "x", "lagu.exe", __import__("io").BytesIO(b"x"))
    with pytest.raises(MediaError):
        save_audio(tmp_path, "x", "lagu.mp3", __import__("io").BytesIO(b""))
    with pytest.raises(MediaError):
        safe_media_path(tmp_path, "../lagu.mp3")
    name = save_audio(tmp_path, "Lagu Keren!", "lagu.mp3", __import__("io").BytesIO(b"abc"))
    assert name.startswith("lagu_keren-") and name.endswith(".mp3")


# --- CLI upload & hub --------------------------------------------------------
def test_cli_upload_and_hub(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from moon_gift.cli import cli

    monkeypatch.setenv("MOON_GIFT_SETTINGS", str(_settings_path(tmp_path)))
    runner = CliRunner()
    song = tmp_path / "lagu.mp3"
    song.write_bytes(b"MP3-CLI")
    sound = tmp_path / "soundboard.mp3"
    sound.write_bytes(b"SFX-CLI")
    replaced = tmp_path / "baru.ogg"
    replaced.write_bytes(b"OGG-CLI")

    res = runner.invoke(cli, ["music", "add", "--name", "Lagu CLI", "--file", str(song), "--id", "lagu_cli"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["id"] == "lagu_cli" and data["audio_url"] == "/api/music/tracks/lagu_cli/audio"

    res = runner.invoke(cli, ["music", "edit", "lagu_cli", "--file", str(replaced), "--name", "Lagu Baru"])
    assert res.exit_code == 0, res.output
    edited = json.loads(res.stdout)
    assert edited["label"] == "Lagu Baru" and edited["file"].endswith(".ogg")

    both = runner.invoke(
        cli, ["music", "add", "--name", "X", "--sound", "music.game", "--file", str(song)]
    )
    assert both.exit_code != 0

    res = runner.invoke(
        cli,
        ["soundboard", "add", "--name", "SFX CLI", "--file", str(sound), "--gift", "Heart Me"],
    )
    assert res.exit_code == 0, res.output
    sfx = json.loads(res.stdout)
    assert sfx["file"].endswith(".mp3") and sfx["audio_url"].startswith("/api/soundboard/")

    listed = json.loads(runner.invoke(cli, ["soundboard", "list"]).output)
    assert any(item["id"] == sfx["id"] and item.get("audio_url") for item in listed)

    played = runner.invoke(cli, ["soundboard", "play", sfx["id"], "--dry-run"])
    assert played.exit_code == 0, played.output
    assert json.loads(played.stdout)["status"] == "browser"

    site = tmp_path / "site"
    _write_site(site)
    with _LocalSite(site) as server:
        res = runner.invoke(cli, ["settings", "set", "plugin_hub_url", server.base_url])
        assert res.exit_code == 0, res.output
        listed_hub = runner.invoke(cli, ["plugins", "hub", "list"])
        assert listed_hub.exit_code == 0, listed_hub.output
        payload = json.loads(listed_hub.stdout)
        assert payload["url"] == server.base_url
        assert payload["items"][0]["id"] == "demo_plugin"
        installed = runner.invoke(cli, ["plugins", "hub", "install", "demo_plugin"])
        assert installed.exit_code == 0, installed.output
        assert json.loads(installed.stdout)["loaded"] is True

    failed = runner.invoke(cli, ["plugins", "hub", "list"])
    assert failed.exit_code != 0
