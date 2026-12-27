from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from api import create_app
from app import GiftService
from errors import CommandError, MusicError
from livechat import LiveChatStore
from music_changer import MusicChanger, MusicStore
from soundboard import SoundboardStore, SoundEntry, build_sound_command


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


# --- livechat ---------------------------------------------------------------
def test_livechat_store_cleans_and_limits():
    store = LiveChatStore(maxlen=2)
    entry = store.add("@Alice", "halo\ndunia\x00")
    assert entry["username"] == "Alice"
    assert entry["message"] == "halo dunia"
    assert store.add("bob", "   ") is None
    store.add("a", "1")
    store.add("b", "2")
    assert [item["username"] for item in store.list()] == ["a", "b"]
    store.clear()
    assert len(store) == 0


def test_engine_handles_comment_and_optional_forward(service):
    result = asyncio.run(service.simulate_chat("viewer1", "hai semua"))
    assert result["message"] == "hai semua"
    assert any(e["type"] == "live_chat" for e in service.bus.recent())

    service.settings.kirim_chat_ke_minecraft = True
    asyncio.run(service.simulate_chat("viewer2", "ke minecraft"))
    commands = [e["data"].get("command") for e in service.bus.recent() if e["type"] == "command_result"]
    assert "say viewer2: ke minecraft" in commands


# --- music changer ----------------------------------------------------------
def test_music_play_and_stop_dry_run(service):
    result = service.music_play("calm")
    assert result["command"] == "playsound minecraft:music.game master @a"
    assert result["track"] == "calm"
    assert service.music.current == "calm"
    custom = service.music_play("block.note_block.bell")
    assert custom["sound"] == "minecraft:block.note_block.bell"
    stopped = service.music_stop()
    assert stopped["command"] == "stopsound @a music"
    assert service.music.current is None


def test_music_rejects_bad_sound_and_player():
    class FakeRcon:
        dry_run = True

        def command(self, command):
            return f"[DRY-RUN] {command}"

    music = MusicChanger(FakeRcon())
    with pytest.raises(CommandError):
        music.play("bad sound!")
    with pytest.raises(CommandError):
        music.play("calm", player="@a; op hacker")


def test_music_store_crud_and_custom_song(service):
    created = service.music_create("Lagu Saya", "mypack:lagu_saya", "Lagu custom")
    assert created["id"] == "lagu_saya"
    assert created["sound"] == "mypack:lagu_saya"

    played = service.music_play("lagu_saya")
    assert played["command"] == "playsound mypack:lagu_saya master @a"
    assert service.music.current == "lagu_saya"

    updated = service.music_update("lagu_saya", {"label": "Lagu Baru", "sound": "mymusic:baru"})
    assert updated["label"] == "Lagu Baru" and updated["sound"] == "mymusic:baru"

    disabled = service.music_toggle("lagu_saya")
    assert disabled["enabled"] is False
    with pytest.raises(MusicError):
        service.music_play("lagu_saya")

    service.music_delete("lagu_saya")
    assert all(t["id"] != "lagu_saya" for t in service.music_tracks())
    with pytest.raises(MusicError):
        service.music_update("lagu_saya", {"label": "X"})

    with pytest.raises(MusicError):
        service.music_create("Lagiu", "music.game", track_id="calm")

    service.music_create("Sementara", "music.game", track_id="tmp")
    reset = service.music_reset()
    assert all(t["id"] != "tmp" for t in reset)
    assert len(reset) == 5


def test_music_store_persists_to_json(tmp_path):
    path = tmp_path / "music.json"
    store = MusicStore(path)
    store.create(label="Favorit", sound="block.note_block.bell")
    reloaded = MusicStore(path)
    track = reloaded.get("favorit")
    assert track.sound == "minecraft:block.note_block.bell"
    assert json.loads(path.read_text(encoding="UTF-8"))[-1]["label"] == "Favorit"


def test_music_api_crud(client):
    created = client.post(
        "/api/actions/music.create",
        json={"label": "Lagu Saya", "sound": "mypack:lagu_saya", "description": "custom"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["id"] == "lagu_saya"
    assert client.get("/api/resources/music").json()["items"][-1]["id"] == "lagu_saya"
    edited = client.post(
        "/api/actions/music.update", json={"id": "lagu_saya", "patch": {"label": "Lagu 2"}}
    )
    assert edited.json()["label"] == "Lagu 2"
    assert client.post("/api/actions/music.toggle", json={"id": "lagu_saya"}).json()["enabled"] is False
    assert client.post("/api/actions/music.play", json={"track": "lagu_saya"}).status_code == 400
    assert client.post("/api/actions/music.delete", json={"id": "lagu_saya"}).status_code == 200
    assert client.post("/api/actions/music.create", json={"label": "X", "sound": "bad sound!"}).status_code == 400
    assert len(client.post("/api/actions/music.reset", json={}).json()["items"]) == 5


# --- soundboard -------------------------------------------------------------
def test_soundboard_store_crud_and_command():
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.mkdtemp())
    store = SoundboardStore(folder / "soundboard.json")
    entry = SoundEntry(name="Bell", sound="block.note_block.bell", pitch=1.5, volume=0.8)
    created = store.create(entry)
    assert created.sound == "minecraft:block.note_block.bell"
    assert store.get(entry.id).name == "Bell"
    updated = store.update(entry.id, {"gift_name": "Heart Me"})
    assert updated.gift_name == "Heart Me"
    assert store.toggle(entry.id).enabled is False
    assert build_sound_command("block.note_block.bell", player="@p", volume=0.5, pitch=2) == (
        "playsound minecraft:block.note_block.bell master @p 0.5 2"
    )
    store.delete(entry.id)
    assert store.list() == []


def test_soundboard_triggered_by_gift(service):
    service.soundboard.create(
        SoundEntry(name="Bell", sound="block.note_block.bell", gift_name="Heart Me")
    )
    result = asyncio.run(service.simulate("Heart Me", quantity=1, username="alice"))
    assert result.status == "dry_run"
    assert [item.command for item in result.results] == [
        "playsound minecraft:block.note_block.bell master @p 1 1"
    ]


def test_soundboard_api_crud(client):
    res = client.post(
        "/api/actions/soundboard.create", json={"name": "Bell", "sound": "block.note_block.bell"}
    )
    assert res.status_code == 200
    entry_id = res.json()["id"]
    assert len(client.get("/api/resources/soundboard").json()) == 1
    played = client.post("/api/actions/soundboard.play", json={"id": entry_id})
    assert played.status_code == 200
    assert played.json()["command"].startswith("playsound minecraft:block.note_block.bell")
    assert client.post(
        "/api/actions/soundboard.update", json={"id": entry_id, "patch": {"pitch": 2}}
    ).json()["pitch"] == 2.0
    assert client.post("/api/actions/soundboard.delete", json={"id": entry_id}).status_code == 200
    assert client.post(
        "/api/actions/soundboard.create", json={"name": "X", "sound": "bad sound"}
    ).status_code == 400


# --- API resource/action consolidation --------------------------------------
def test_api_new_features(client, service):
    assert client.post("/api/actions/livechat.create", json={"username": "u", "message": "hai"}).status_code == 200
    assert client.get("/api/resources/livechat").json()["items"][0]["message"] == "hai"
    assert client.post("/api/actions/livechat.clear", json={}).status_code == 200
    assert client.get("/api/resources/livechat").json()["items"] == []
    assert client.get("/api/resources/music").json()["items"]
    assert client.post("/api/actions/music.play", json={"track": "calm"}).status_code == 200
    assert client.post("/api/actions/music.stop", json={}).status_code == 200
    assert client.get("/api/status").json()["music"] is None
    rule = client.post("/api/actions/rules.create", json={"gift_name": "Heart Me", "command": "give @p apple"})
    assert rule.json()["id"]
    logs = client.get("/api/resources/logs").json()["items"]
    assert logs
    prompt = client.post("/api/actions/website.save_prompt", json={"content": "# Prompt tes"})
    assert prompt.status_code == 200
    assert client.get("/api/resources/website_prompt").json()["content"] == "# Prompt tes"
