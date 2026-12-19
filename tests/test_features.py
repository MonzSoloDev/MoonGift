from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from moon_gift.api import create_app
from moon_gift.app import GiftService
from moon_gift.errors import CommandError, MusicError, PluginError
from moon_gift.livechat import LiveChatStore
from moon_gift.music_changer import MusicChanger, MusicStore
from moon_gift.plugin_hub import PluginHub
from moon_gift.plugin_maker import create_plugin, slugify
from moon_gift.soundboard import SoundboardStore, SoundEntry, build_sound_command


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
        "website_dir": str(tmp_path / "website"),
        "plugin_state_pathfile": str(tmp_path / "plugins.json"),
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

    service.settings.livechat_to_minecraft = True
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
        "/api/music/tracks",
        json={"label": "Lagu Saya", "sound": "mypack:lagu_saya", "description": "custom"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["id"] == "lagu_saya"
    assert client.get("/api/music/tracks").json()["items"][-1]["id"] == "lagu_saya"
    edited = client.put("/api/music/tracks/lagu_saya", json={"label": "Lagu 2"})
    assert edited.json()["label"] == "Lagu 2"
    assert client.post("/api/music/tracks/lagu_saya/toggle").json()["enabled"] is False
    assert client.post("/api/music/play", json={"track": "lagu_saya"}).status_code == 400
    assert client.delete("/api/music/tracks/lagu_saya").status_code == 200
    assert client.post("/api/music/tracks", json={"label": "X", "sound": "bad sound!"}).status_code == 400
    assert len(client.post("/api/music/reset").json()["items"]) == 5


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
    res = client.post("/api/soundboard", json={"name": "Bell", "sound": "block.note_block.bell"})
    assert res.status_code == 200
    entry_id = res.json()["id"]
    assert len(client.get("/api/soundboard").json()) == 1
    played = client.post(f"/api/soundboard/{entry_id}/play")
    assert played.status_code == 200
    assert played.json()["command"].startswith("playsound minecraft:block.note_block.bell")
    assert client.put(f"/api/soundboard/{entry_id}", json={"pitch": 2}).json()["pitch"] == 2.0
    assert client.delete(f"/api/soundboard/{entry_id}").status_code == 200
    assert client.post("/api/soundboard", json={"name": "X", "sound": "bad sound"}).status_code == 400


# --- plugin hub & maker -----------------------------------------------------
def test_plugin_maker_slug_and_create(tmp_path):
    assert slugify("Gift Announcer!") == "gift_announcer"
    assert slugify("123 cool") == "plugin_123_cool"
    plugins_dir = tmp_path / "plugins"
    created = create_plugin(plugins_dir, "Gift Announcer", "Balas gift")
    assert created["id"] == "gift_announcer"
    assert (plugins_dir / "gift_announcer.py").exists()
    with pytest.raises(PluginError):
        create_plugin(plugins_dir, "Gift Announcer")
    with pytest.raises(PluginError):
        create_plugin(plugins_dir, "!!!")


def test_plugin_hub_load_dispatch_disable(service, tmp_path):
    hub = PluginHub(
        tmp_path / "plugins",
        tmp_path / "plugins.json",
        rcon=service.rcon,
        bus=service.bus,
        settings_provider=service.get_settings,
    )
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "demo.py").write_text(
        'NAME = "Demo"\nVERSION = "1.0.0"\nDESCRIPTION = "uji"\n'
        "def on_load(ctx): ctx.calls = ['load']\n"
        "def on_gift(event, ctx): ctx.calls.append(event['gift_name'])\n"
        "def on_chat(msg, ctx): ctx.calls.append(msg['message'])\n",
        encoding="UTF-8",
    )
    items = hub.list_plugins()
    assert items[0]["id"] == "demo" and items[0]["loaded"] is False
    assert items[0]["hooks"] == ["on_load", "on_gift", "on_chat"]

    hub.load("demo")
    assert hub.loaded_count() == 1
    asyncio.run(hub.dispatch("on_gift", {"gift_name": "Heart Me"}))
    asyncio.run(hub.dispatch("on_chat", {"message": "hai"}))
    ctx = hub._loaded["demo"]["context"]
    assert ctx.calls == ["load", "Heart Me", "hai"]

    hub.disable("demo")
    assert hub.loaded_count() == 0
    assert hub.list_plugins()[0]["enabled"] is False
    hub.enable("demo")
    assert hub.loaded_count() == 1

    with pytest.raises(ValueError):
        hub.load("../jahat")


def test_plugin_error_is_isolated(service, tmp_path):
    hub = PluginHub(tmp_path / "plugins", tmp_path / "plugins.json", rcon=service.rcon, bus=service.bus)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "broken.py").write_text("raise RuntimeError('rusak')\n", encoding="UTF-8")
    with pytest.raises(PluginError):
        hub.load("broken")
    assert hub.loaded_count() == 0
    assert hub.list_plugins()[0]["error"]


def test_plugin_api(client):
    created = client.post("/api/plugins", json={"name": "Gift Announcer", "description": "demo"})
    assert created.status_code == 200
    assert created.json()["id"] == "gift_announcer"
    items = client.get("/api/plugins").json()["items"]
    assert items[0]["id"] == "gift_announcer" and items[0]["loaded"] is True
    assert client.post("/api/plugins/gift_announcer/disable").json()["enabled"] is False
    assert client.post("/api/plugins/gift_announcer/enable").json()["loaded"] is True


def test_cli_new_features(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from moon_gift.cli import cli

    monkeypatch.setenv("MOON_GIFT_SETTINGS", str(_settings_path(tmp_path)))
    runner = CliRunner()

    res = runner.invoke(cli, ["livechat", "say", "alice", "halo"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["message"] == "halo"
    assert runner.invoke(cli, ["livechat", "show"]).exit_code == 0

    res = runner.invoke(cli, ["music", "play", "calm", "--dry-run"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["command"] == "playsound minecraft:music.game master @a"

    res = runner.invoke(cli, ["music", "add", "--name", "Lagu Saya", "--sound", "mypack:lagu_saya"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["id"] == "lagu_saya"
    res = runner.invoke(cli, ["music", "edit", "lagu_saya", "--name", "Lagu Baru"])
    assert res.exit_code == 0 and json.loads(res.stdout)["label"] == "Lagu Baru"
    assert runner.invoke(cli, ["music", "remove", "lagu_saya"]).exit_code == 0
    assert any(t["id"] == "lagu_saya" for t in json.loads(runner.invoke(cli, ["music", "list"]).stdout)["items"]) is False

    res = runner.invoke(
        cli, ["soundboard", "add", "--name", "Bell", "--sound", "block.note_block.bell", "--gift", "Heart Me"]
    )
    assert res.exit_code == 0, res.output
    entry_id = json.loads(res.stdout)["id"]
    res = runner.invoke(cli, ["soundboard", "play", entry_id, "--dry-run"])
    assert res.exit_code == 0 and "playsound" in json.loads(res.stdout)["command"]

    res = runner.invoke(cli, ["plugins", "create", "Gift Announcer", "--description", "demo"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["loaded"] is True
    res = runner.invoke(cli, ["plugins", "list"])
    assert json.loads(res.stdout)[0]["id"] == "gift_announcer"


def test_api_new_features(client):
    assert client.post("/api/livechat", json={"username": "u", "message": "hai"}).status_code == 200
    assert client.get("/api/livechat").json()["items"][0]["message"] == "hai"
    assert client.delete("/api/livechat").status_code == 200
    assert client.get("/api/music/tracks").json()["items"]
    assert client.post("/api/music/play", json={"track": "calm"}).status_code == 200
    assert client.post("/api/music/stop", json={}).status_code == 200
    assert client.get("/api/status").json()["music"] is None
    assert client.post("/api/rules", json={"gift_name": "Heart Me", "command": "give @p apple"}).json()["id"]
