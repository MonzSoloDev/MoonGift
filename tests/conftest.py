from __future__ import annotations

import json
from pathlib import Path

import pytest

from moon_gift.config import Settings
from moon_gift.gift_catalog import GiftCatalog
from moon_gift.models import Rule
from moon_gift.rules import RuleEngine, RuleStore


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        tiktok_username="tester",
        gift_id_pathfile=str(tmp_path / "gift_id.json"),
        gift_id_pathfile_backup=str(tmp_path / "backup.txt"),
        rules_pathfile=str(tmp_path / "rules.json"),
        log_dir=str(tmp_path / "logs"),
        rcon={"host": "127.0.0.1","port":25575,"password":"123","timeout":5.0},
    )


@pytest.fixture
def catalog(settings) -> GiftCatalog:
    path = Path(settings.gift_id_pathfile)
    path.write_text(json.dumps({"Heart Me": 7934, "Rose": 5655}), encoding="UTF-8")
    Path(settings.gift_id_pathfile_backup).write_text(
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
