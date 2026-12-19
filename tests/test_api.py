from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from moon_gift.api import create_app
from moon_gift.app import GiftService


@pytest.fixture
def service(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings = {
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
        "rcon": {"host": "127.0.0.1", "port": 25575, "password": "supersecret", "timeout": 1},
    }
    settings_path.write_text(json.dumps(settings), encoding="UTF-8")
    (tmp_path / "gift_id.json").write_text(json.dumps({"Heart Me": 7934}), encoding="UTF-8")
    (tmp_path / "backup.txt").write_text(
        "[7934] -> Heart Me -> (DIAMOND: 1)\n", encoding="UTF-8"
    )
    return GiftService(settings_path, dry_run=True)


@pytest.fixture
def client(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = None
    return TestClient(create_app(service))


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_settings_masks_password(client):
    data = client.get("/api/settings").json()
    assert data["rcon"]["password"] == "***"
    assert "supersecret" not in json.dumps(data)


def test_settings_update_keeps_password_when_masked(client):
    result = client.put("/api/settings", json={"rcon": {"password": "***", "port": 25576}})
    assert result.status_code == 200
    assert result.json()["rcon"]["port"] == 25576
    assert result.json()["rcon"]["password"] == "***"


def test_rules_crud_and_simulate(client):
    created = client.post(
        "/api/rules",
        json={"gift_name": "Heart Me", "command": "give @p apple {amount}", "multiplier": 2},
    )
    assert created.status_code == 200
    rule_id = created.json()["id"]
    assert len(client.get("/api/rules").json()) == 1

    sim = client.post("/api/simulate", json={"gift_name": "Heart Me", "quantity": 3, "username": "u"})
    assert sim.status_code == 200
    payload = sim.json()
    assert payload["status"] == "dry_run"
    assert payload["results"][0]["command"] == "give @p apple 6"

    toggled = client.post(f"/api/rules/{rule_id}/toggle")
    assert toggled.json()["enabled"] is False
    assert client.delete(f"/api/rules/{rule_id}").status_code == 200
    assert client.get("/api/rules").json() == []


def test_invalid_rule_command_rejected(client):
    res = client.post("/api/rules", json={"gift_name": "Rose", "command": "stop"})
    assert res.status_code == 400


def test_gifts_search(client):
    res = client.get("/api/gifts?search=heart")
    assert res.status_code == 200
    assert res.json()["items"][0]["name"] == "Heart Me"


def test_rcon_test_dry_run_and_validation(client):
    ok = client.post("/api/rcon/test", json={"command": "say hello"})
    assert ok.status_code == 200
    assert ok.json()["response"] == "[DRY-RUN] say hello"
    bad = client.post("/api/rcon/test", json={"command": "op hacker"})
    assert bad.status_code == 400


def test_auth_token_required(service, monkeypatch):
    monkeypatch.setenv("MOON_GIFT_API_TOKEN", "secret-token")
    service = GiftService(service.config.file_path, dry_run=True)
    service.api_token = "secret-token"
    client = TestClient(create_app(service))
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-API-Token": "secret-token"}).status_code == 200
    assert client.get("/healthz").status_code == 200


def test_unknown_rule_returns_404(client):
    res = client.delete("/api/rules/does-not-exist")
    assert res.status_code == 404


def test_shutdown_endpoint_requires_token_and_runs_hooks(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "secret-token"
    called = []
    service.add_shutdown_hook(lambda: called.append("shutdown"))
    client = TestClient(create_app(service))
    assert client.post("/api/shutdown").status_code == 401
    res = client.post("/api/shutdown", headers={"X-API-Token": "secret-token"})
    assert res.status_code == 200
    assert res.json() == {"status": "shutting_down"}
    assert called == ["shutdown"]
    assert service.shutdown_requested
    # Panggilan kedua tetap sukses tetapi hook tidak dijalankan ulang.
    again = client.post("/api/shutdown", headers={"X-API-Token": "secret-token"})
    assert again.status_code == 200
    assert called == ["shutdown"]


def test_shutdown_hook_added_late_still_runs(service):
    calls = []
    assert service.request_shutdown() is False
    service.add_shutdown_hook(lambda: calls.append(1))
    assert calls == [1]


def test_shutdown_fallback_signal_without_hook(service, monkeypatch):
    import threading

    fired = threading.Event()
    monkeypatch.setattr("moon_gift.api._signal_shutdown", fired.set)
    client = TestClient(create_app(service))
    res = client.post("/api/shutdown")
    assert res.status_code == 200
    assert res.json() == {"status": "shutting_down"}
    assert fired.wait(1.5)


def test_web_ui_assets_match_index(client):
    index = client.get("/")
    assert index.status_code == 200
    assert "/static/styles.css" in index.text
    assert "/static/logic.js" in index.text
    assert client.get("/static/styles.css").status_code == 200
    js = client.get("/static/logic.js")
    assert js.status_code == 200
    assert "btn-site-prompt-save" in js.text
