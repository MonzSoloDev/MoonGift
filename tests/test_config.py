from __future__ import annotations

import json

import pytest

from moon_gift.config import ConfigManager, Settings
from moon_gift.errors import ConfigError


def test_load_creates_defaults_when_missing(tmp_path):
    manager = ConfigManager(tmp_path / "settings.json")
    settings = manager.ensure_exists()
    assert isinstance(settings, Settings)
    assert (tmp_path / "settings.json").exists()


def test_update_nested_and_validate(tmp_path):
    manager = ConfigManager(tmp_path / "settings.json")
    manager.ensure_exists()
    updated = manager.update({"rcon": {"port": 25576}, "tiktok_username": "@newuser"})
    assert updated.rcon.port == 25576
    assert updated.rcon.host == "127.0.0.1"
    assert updated.tiktok_username == "newuser"
    assert json.loads((tmp_path / "settings.json").read_text())["rcon"]["port"] == 25576


def test_invalid_settings_rejected_without_corrupting_file(tmp_path):
    path = tmp_path / "settings.json"
    manager = ConfigManager(path)
    manager.ensure_exists()
    before = path.read_text()
    with pytest.raises(ConfigError):
        manager.update({"rcon": {"port": 99999}})
    assert path.read_text() == before


def test_corrupt_settings_raises_config_error(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="UTF-8")
    manager = ConfigManager(path)
    with pytest.raises(ConfigError):
        manager.load()


def test_rcon_config_hides_password_in_repr():
    settings = Settings(rcon={"password": "supersecret"})
    assert "supersecret" not in repr(settings.rcon)
    assert "supersecret" not in str(settings.rcon)
