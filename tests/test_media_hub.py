"""Test fitur upload audio (MP3 lagu/soundboard) dan penyajian website statis."""

from __future__ import annotations

import asyncio
import io
import json

import pytest
from fastapi.testclient import TestClient

from api import create_app
from app import GiftService
from errors import MediaError
from soundboard import SoundEntry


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


# --- upload file audio music -------------------------------------------------
def test_music_upload_play_download_and_cleanup(client, service, tmp_path):
    res = client.post(
        "/api/actions/music.upload",
        data={"label": "Lagu HP", "description": "dari hp", "id": "lagu_hp"},
        files={"file": ("lagu.mp3", b"ID3-FAKE-MP3-DATA", "audio/mpeg")},
    )
    assert res.status_code == 200, res.text
    track = res.json()
    assert track["id"] == "lagu_hp"
    assert track["label"] == "Lagu HP"
    assert track["sound"] is None
    assert track["file"].endswith(".mp3")
    assert track["audio_url"] == "/api/resources/music_audio?id=lagu_hp"
    stored = tmp_path / "music" / track["file"]
    assert stored.read_bytes() == b"ID3-FAKE-MP3-DATA"

    audio = client.get("/api/resources/music_audio?id=lagu_hp")
    assert audio.status_code == 200
    assert audio.content == b"ID3-FAKE-MP3-DATA"
    assert audio.headers["content-type"].startswith("audio/mpeg")

    played = client.post("/api/actions/music.play", json={"track": "lagu_hp"})
    assert played.status_code == 200
    payload = played.json()
    assert payload["status"] == "browser"
    assert payload["audio_url"] == "/api/resources/music_audio?id=lagu_hp"
    assert payload["play_id"]
    assert "command" not in payload
    events = [e for e in service.bus.recent() if e["type"] == "music_changed"]
    assert events[-1]["data"]["action"] == "play"
    assert events[-1]["data"]["audio_url"] == "/api/resources/music_audio?id=lagu_hp"

    stopped = client.post("/api/actions/music.stop", json={})
    assert stopped.json()["status"] == "browser"
    assert service.music.current is None

    # Ganti file audio: file lama dihapus, file baru tersimpan.
    replaced = client.post(
        "/api/actions/music.replace_audio",
        data={"id": "lagu_hp"},
        files={"file": ("baru.wav", b"RIFF-WAV-BARU", "audio/wav")},
    )
    assert replaced.status_code == 200, replaced.text
    new_track = replaced.json()
    assert new_track["file"].endswith(".wav")
    assert not stored.exists()
    new_stored = tmp_path / "music" / new_track["file"]
    assert new_stored.read_bytes() == b"RIFF-WAV-BARU"
    assert client.get("/api/resources/music_audio?id=lagu_hp").content == b"RIFF-WAV-BARU"

    # Hapus trek ikut menghapus file di disk.
    assert client.post("/api/actions/music.delete", json={"id": "lagu_hp"}).status_code == 200
    assert not new_stored.exists()
    assert client.get("/api/resources/music_audio?id=lagu_hp").status_code == 404


def test_music_upload_rejects_bad_extension_and_missing_file(client, tmp_path):
    bad = client.post(
        "/api/actions/music.upload",
        data={"label": "Bukan Audio"},
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "media_error"
    assert not list((tmp_path / "music").glob("*")) if (tmp_path / "music").exists() else True

    missing = client.get("/api/resources/music_audio?id=tidak_ada")
    assert missing.status_code == 404

    empty = client.post(
        "/api/actions/music.upload",
        data={"label": "Kosong"},
        files={"file": ("kosong.mp3", b"", "audio/mpeg")},
    )
    assert empty.status_code == 400
    assert "kosong" in empty.json()["error"]["message"].lower()


# --- upload file audio soundboard --------------------------------------------
def test_soundboard_upload_play_and_api(client, service, tmp_path):
    res = client.post(
        "/api/actions/soundboard.upload",
        data={"name": "Soundboard HP", "volume": "0.5", "pitch": "1.2", "gift_name": "Heart Me"},
        files={"file": ("soundboard.mp3", b"FAKE-SOUNDBOARD-MP3", "audio/mpeg")},
    )
    assert res.status_code == 200, res.text
    entry = res.json()
    entry_id = entry["id"]
    assert entry["name"] == "Soundboard HP"
    assert entry["sound"] is None
    assert entry["file"].endswith(".mp3")
    assert entry["audio_url"] == f"/api/resources/soundboard_audio?id={entry_id}"
    assert entry["gift_name"] == "Heart Me"
    stored = tmp_path / "soundboard" / entry["file"]
    assert stored.read_bytes() == b"FAKE-SOUNDBOARD-MP3"

    audio = client.get(f"/api/resources/soundboard_audio?id={entry_id}")
    assert audio.status_code == 200
    assert audio.content == b"FAKE-SOUNDBOARD-MP3"

    played = client.post("/api/actions/soundboard.play", json={"id": entry_id})
    assert played.status_code == 200, played.text
    payload = played.json()
    assert payload["status"] == "browser"
    assert payload["play_id"]
    assert payload["audio_url"] == f"/api/resources/soundboard_audio?id={entry_id}"
    assert "command" not in payload
    events = [e for e in service.bus.recent() if e["type"] == "soundboard_played"]
    assert events[-1]["data"]["play_id"] == payload["play_id"]
    assert events[-1]["data"]["source"] == "manual"

    # Update metadata tetap boleh; update field file ditolak.
    updated = client.post(
        "/api/actions/soundboard.update", json={"id": entry_id, "patch": {"pitch": 1.7}}
    )
    assert updated.status_code == 200
    assert updated.json()["pitch"] == 1.7
    assert client.post(
        "/api/actions/soundboard.update", json={"id": entry_id, "patch": {"file": "../x.mp3"}}
    ).status_code == 400

    listed = client.get("/api/resources/soundboard").json()
    assert listed[0]["audio_url"] == f"/api/resources/soundboard_audio?id={entry_id}"

    replaced = client.post(
        "/api/actions/soundboard.replace_audio",
        data={"id": entry_id},
        files={"file": ("baru.ogg", b"OGG-DATA", "audio/ogg")},
    )
    assert replaced.status_code == 200
    assert replaced.json()["file"].endswith(".ogg")
    assert not stored.exists()
    new_stored = tmp_path / "soundboard" / replaced.json()["file"]
    assert new_stored.exists()

    assert client.post("/api/actions/soundboard.delete", json={"id": entry_id}).status_code == 200
    assert not new_stored.exists()
    assert client.get(f"/api/resources/soundboard_audio?id={entry_id}").status_code == 404


def test_soundboard_gift_triggers_file_event(service):
    created = service.soundboard_create_file(
        name="Jumpscare",
        filename="soundboard.mp3",
        fileobj=io.BytesIO(b"MP3-SFX"),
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
    assert data["audio_url"] == f"/api/resources/soundboard_audio?id={created['id']}"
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
        fileobj=io.BytesIO(b"MP3-SFX"),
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
        "/api/actions/music.upload",
        headers={"X-API-Token": "rahasia"},
        data={"label": "Lagu Token", "id": "lagu_token"},
        files={"file": ("lagu.mp3", b"MP3-TOKEN", "audio/mpeg")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert tc.get("/api/resources/music_audio?id=lagu_token").status_code == 401
    ok = tc.get("/api/resources/music_audio?id=lagu_token&token=rahasia")
    assert ok.status_code == 200 and ok.content == b"MP3-TOKEN"
    wrong = tc.get("/api/resources/music_audio?id=lagu_token&token=salah")
    assert wrong.status_code == 401


# --- website statis & settings usang ----------------------------------------
def test_hub_placeholder_and_removed_site(client):
    redirect = client.get("/hub", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/hub/"
    index = client.get("/hub/")
    assert index.status_code == 200
    assert "text/html" in index.headers["content-type"]
    assert "theme-toggle" in index.text
    assert 'data-theme="' in index.text
    # Website statis lama sudah dihapus: tidak ada katalog/file plugin lagi.
    assert client.get("/hub/catalog.json").status_code == 404
    assert client.get("/hub/plugins/demo.py").status_code == 404
    traversal = client.get("/hub/%2e%2e/%2e%2e/README.md")
    assert traversal.status_code == 404
    assert "root =" not in traversal.text


def test_obsolete_plugin_settings_are_ignored(tmp_path):
    service = GiftService(
        _settings_path(
            tmp_path,
            plugin_hub_dir="plugin_hub_site",
            plugin_hub_url="http://127.0.0.1:8000/hub",
            folder_plugin=str(tmp_path / "plugins"),
        ),
        dry_run=True,
    )
    dumped = service.settings.model_dump()
    assert "plugin_hub_dir" not in dumped
    assert "plugin_hub_url" not in dumped
    assert "folder_plugin" not in dumped
    assert service.moonapi.active is False


def test_music_media_helper_rejects_unsafe_names(tmp_path):
    from media import safe_media_path, save_audio

    with pytest.raises(MediaError):
        save_audio(tmp_path, "x", "lagu.exe", io.BytesIO(b"x"))
    with pytest.raises(MediaError):
        save_audio(tmp_path, "x", "lagu.mp3", io.BytesIO(b""))
    with pytest.raises(MediaError):
        safe_media_path(tmp_path, "../lagu.mp3")
    name = save_audio(tmp_path, "Lagu Keren!", "lagu.mp3", io.BytesIO(b"abc"))
    assert name.startswith("lagu_keren-") and name.endswith(".mp3")
