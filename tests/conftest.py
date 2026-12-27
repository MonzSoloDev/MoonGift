from __future__ import annotations

import json
from pathlib import Path

import pytest

from config import Settings
from gift_catalog import GiftCatalog
from models import Rule
from rules import RuleEngine, RuleStore


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        username_tiktok="tester",
        file_katalog_gift=str(tmp_path / "gift_id.json"),
        file_backup_gift=str(tmp_path / "backup.txt"),
        file_aturan=str(tmp_path / "rules.json"),
        folder_log=str(tmp_path / "logs"),
        folder_web=str(tmp_path / "website"),
        folder_backup_website=str(tmp_path / "website_backups"),
        minecraft_rcon={"alamat": "127.0.0.1", "port": 25575, "kata_sandi": "123", "batas_waktu": 5.0},
    )


@pytest.fixture
def catalog(settings) -> GiftCatalog:
    path = Path(settings.file_katalog_gift)
    path.write_text(json.dumps({"Heart Me": 7934, "Rose": 5655}), encoding="UTF-8")
    Path(settings.file_backup_gift).write_text(
        "[7934] -> Heart Me -> (DIAMOND: 1)\n[5655] -> Rose -> (DIAMOND: 1)\n",
        encoding="UTF-8",
    )
    return GiftCatalog(settings)


@pytest.fixture
def rule_store(tmp_path) -> RuleStore:
    return RuleStore(tmp_path / "rules.json")


@pytest.fixture
def rules(rule_store) -> RuleEngine:
    engine = RuleEngine(rule_store, target_player="@p", rate_limit_per_second=1000)
    rule_store.create(
        Rule(gift_name="Heart Me", command="give {player} apple {amount}")
    )
    return engine
