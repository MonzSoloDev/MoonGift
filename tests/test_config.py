from __future__ import annotations

import json

import pytest

from config import ConfigManager, MoonAPIConfig, Settings
from errors import ConfigError


def test_load_creates_defaults_when_missing(tmp_path):
    manager = ConfigManager(tmp_path / "settings.json")
    settings = manager.ensure_exists()
    assert isinstance(settings, Settings)
    assert (tmp_path / "settings.json").exists()


def test_update_nested_and_validate(tmp_path):
    manager = ConfigManager(tmp_path / "settings.json")
    manager.ensure_exists()
    updated = manager.update(
        {"minecraft_rcon": {"port": 25576}, "username_tiktok": "@newuser", "tema_dashboard": "dark"}
    )
    assert updated.minecraft_rcon.port == 25576
    assert updated.minecraft_rcon.alamat == "127.0.0.1"
    assert updated.username_tiktok == "newuser"
    assert updated.tema_dashboard == "dark"
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data["minecraft_rcon"]["port"] == 25576
    assert data["versi_skema"] == 2
    assert data["folder_backup_website"]
    assert data["folder_web"] == "src/web"
    assert data["moonapi"]["aktif"] is False


def test_invalid_settings_rejected_without_corrupting_file(tmp_path):
    path = tmp_path / "settings.json"
    manager = ConfigManager(path)
    manager.ensure_exists()
    before = path.read_text()
    with pytest.raises(ConfigError):
        manager.update({"minecraft_rcon": {"port": 99999}})
    assert path.read_text() == before

    with pytest.raises(ConfigError):
        manager.update({"tema_dashboard": "ungu"})


def test_corrupt_settings_raises_config_error(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="UTF-8")
    manager = ConfigManager(path)
    with pytest.raises(ConfigError):
        manager.load()


def test_legacy_settings_are_migrated_and_missing_defaults_merged(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "tiktok_username": "lama",
                "rcon": {"password": "rahasia"},
                "folder_plugin": "plugins",
                "plugin_hub_url": "http://127.0.0.1:8000/hub",
            }
        ),
        encoding="UTF-8",
    )
    settings = ConfigManager(path).load()
    assert settings.username_tiktok == "lama"
    assert settings.minecraft_rcon.kata_sandi == "rahasia"
    assert settings.folder_backup_website == "data/backups/website"
    assert settings.tema_dashboard == "light"
    assert "folder_plugin" not in settings.model_dump()
    saved = json.loads(path.read_text(encoding="UTF-8"))
    assert "folder_plugin" not in saved and "plugin_hub_url" not in saved
    assert saved["versi_skema"] == 2


def test_rcon_and_moonapi_secrets_hidden_in_repr():
    settings = Settings(
        minecraft_rcon={"kata_sandi": "supersecret"},
        moonapi={"kunci_api": "kunci-rahasia"},
    )
    assert "supersecret" not in repr(settings.minecraft_rcon)
    assert "supersecret" not in str(settings.minecraft_rcon)
    assert "kunci-rahasia" not in repr(settings.moonapi)
    assert "kunci-rahasia" not in str(settings.moonapi)


def test_moonapi_config_validation():
    cfg = MoonAPIConfig(url_dasar="http://127.0.0.1:8100/", jalur_health="/health")
    assert cfg.url_dasar == "http://127.0.0.1:8100"
    assert cfg.jalur_health == "/health"
    with pytest.raises(ValueError):
        MoonAPIConfig(url_dasar="ftp://salah")
    with pytest.raises(ValueError):
        MoonAPIConfig(jalur_event="../jahat")
