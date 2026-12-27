from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from api import create_app
from app import GiftService


@pytest.fixture
def service(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings = {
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
        "minecraft_rcon": {
            "alamat": "127.0.0.1",
            "port": 25575,
            "kata_sandi": "supersecret",
            "batas_waktu": 1,
        },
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
    assert client.get("/api/health").json() == {"status": "ok"}


def test_status_includes_moonapi_and_theme(client):
    data = client.get("/api/status").json()
    assert data["theme"] in {"light", "dark"}
    assert data["moonapi"]["aktif"] is False
    assert data["moonapi"]["kunci_api_terisi"] is False
    assert "rahasia" not in json.dumps(data["moonapi"])


def test_settings_masks_secrets(client):
    data = client.get("/api/settings").json()
    assert data["minecraft_rcon"]["kata_sandi"] == "***"
    assert data["moonapi"]["kunci_api"] == "***"
    assert "supersecret" not in json.dumps(data)
    assert data["versi_skema"] == 2
    assert "folder_backup_website" in data


def test_settings_update_keeps_secret_when_masked(client, service):
    result = client.put(
        "/api/settings",
        json={"minecraft_rcon": {"kata_sandi": "***", "port": 25576}, "tema_dashboard": "dark"},
    )
    assert result.status_code == 200, result.text
    assert result.json()["minecraft_rcon"]["port"] == 25576
    assert result.json()["minecraft_rcon"]["kata_sandi"] == "***"
    assert result.json()["tema_dashboard"] == "dark"
    assert service.settings.minecraft_rcon.kata_sandi == "supersecret"
    assert service.settings.tema_dashboard == "dark"


def test_settings_invalid_value_rejected_without_changing_file(client, service):
    before = service.settings.model_dump(mode="json")
    res = client.put("/api/settings", json={"minecraft_rcon": {"port": 99999}})
    assert res.status_code == 400
    assert service.settings.model_dump(mode="json") == before


def test_rules_crud_and_simulate(client):
    created = client.post(
        "/api/actions/rules.create",
        json={"gift_name": "Heart Me", "command": "give @p apple {amount}", "multiplier": 2},
    )
    assert created.status_code == 200, created.text
    rule_id = created.json()["id"]
    rules = client.get("/api/resources/rules").json()
    assert len(rules) == 1

    sim = client.post(
        "/api/actions/simulate",
        json={"gift_name": "Heart Me", "quantity": 3, "username": "u"},
    )
    assert sim.status_code == 200
    payload = sim.json()
    assert payload["status"] == "dry_run"
    assert payload["results"][0]["command"] == "give @p apple 6"

    toggled = client.post("/api/actions/rules.toggle", json={"id": rule_id})
    assert toggled.json()["enabled"] is False
    updated = client.post(
        "/api/actions/rules.update", json={"id": rule_id, "patch": {"command": "say halo"}}
    )
    assert updated.status_code == 200
    assert client.post("/api/actions/rules.delete", json={"id": rule_id}).status_code == 200
    assert client.get("/api/resources/rules").json() == []


def test_invalid_rule_command_rejected(client):
    res = client.post("/api/actions/rules.create", json={"gift_name": "Rose", "command": "stop"})
    assert res.status_code == 400


def test_unknown_action_and_resource_return_404(client):
    assert client.delete("/api/actions/rules.delete").status_code == 405
    assert client.post("/api/actions/rules.delete", json={"id": "tidak-ada"}).status_code == 404
    assert client.post("/api/actions/tidak.ada", json={}).status_code == 404
    assert client.get("/api/resources/tidak_ada").status_code == 404


def test_gifts_search(client):
    res = client.get("/api/resources/gifts?search=heart")
    assert res.status_code == 200
    assert res.json()["items"][0]["name"] == "Heart Me"


def test_rcon_test_dry_run_and_validation(client):
    ok = client.post("/api/actions/rcon.test", json={"command": "say hello"})
    assert ok.status_code == 200
    assert ok.json()["response"] == "[DRY-RUN] say hello"
    bad = client.post("/api/actions/rcon.test", json={"command": "op hacker"})
    assert bad.status_code == 400


def test_auth_token_required(service, monkeypatch):
    monkeypatch.setenv("MOON_GIFT_API_TOKEN", "secret-token")
    service = GiftService(service.config.file_path, dry_run=True)
    service.api_token = "secret-token"
    client = TestClient(create_app(service))
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-API-Token": "secret-token"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_shutdown_action_runs_hooks(service, monkeypatch):
    monkeypatch.delenv("MOON_GIFT_API_TOKEN", raising=False)
    service.api_token = "secret-token"
    called = []
    service.add_shutdown_hook(lambda: called.append("shutdown"))
    client = TestClient(create_app(service))
    assert client.post("/api/actions/shutdown").status_code == 401
    res = client.post("/api/actions/shutdown", headers={"X-API-Token": "secret-token"})
    assert res.status_code == 200
    assert res.json() == {"status": "shutting_down"}
    assert called == ["shutdown"]
    assert service.shutdown_requested


def test_shutdown_hook_added_late_still_runs(service):
    calls = []
    assert service.request_shutdown() is False
    service.add_shutdown_hook(lambda: calls.append(1))
    assert calls == [1]


def test_moonapi_mock_adapter(client, service):
    health = client.post("/api/moonapi/health", json={})
    assert health.status_code == 200
    assert health.json()["mock"] is True and health.json()["active"] is False

    generic = client.post("/api/moonapi/request", json={"method": "GET", "path": "/apa-saja"})
    assert generic.status_code == 200
    assert generic.json()["mock"] is True
    assert generic.json()["path"] == "/apa-saja"

    sent = client.post("/api/moonapi/send", json={"event": "gift", "data": {"qty": 2}})
    assert sent.status_code == 200
    assert sent.json()["mock"] is True
    assert sent.json()["event"] == "gift"

    missing_path = client.post("/api/moonapi/request", json={"method": "GET"})
    assert missing_path.status_code == 400

    unknown = client.post("/api/moonapi/unknown", json={})
    assert unknown.status_code == 404


def test_web_ui_assets_match_index(client):
    for path, prefix in (("/", "/panel"), ("/dashboard", "/static"), ("/preview", "/static")):
        index = client.get(path)
        assert index.status_code == 200
        assert f"{prefix}/styles.css" in index.text
        assert f"{prefix}/logic.js" in index.text
        assert re.search(rf'{prefix}/logic\.js\?v=\d+', index.text)
        assert "theme-toggle" in index.text
        assert "__GIFT_TOKEN_VALUE__" not in index.text
        assert 'data-theme="' in index.text
    assert client.get("/static/styles.css").status_code == 200
    js = client.get("/static/logic.js")
    assert js.status_code == 200
    assert "/api/resources/" in js.text
    assert "/api/actions/" in js.text
    panel_html = client.get("/").text
    assert 'id="site-history"' in panel_html
    assert 'id="site-preview"' in panel_html
    assert "/panel/styles.css" in panel_html
    dashboard_html = client.get("/dashboard").text
    assert 'id="gift-quit-panel"' in dashboard_html
    assert 'href="/"' in dashboard_html
    assert "Quit ke Panel Utama" in dashboard_html
    assert "/panel/styles.css" not in dashboard_html
    panel_js = client.get("/panel/logic.js")
    assert panel_js.status_code == 200
    assert 'data-op="activate"' in panel_js.text
    assert 'website.${op}' in panel_js.text
    assert client.get("/panel/styles.css").status_code == 200
    assert client.get("/panel/../api.py").status_code == 404
