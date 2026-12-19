from __future__ import annotations

import asyncio
import json
from pathlib import Path

from moon_gift.gift_catalog import GiftCatalog


def test_load_search_and_diamond(catalog):
    ids = catalog.load_gift_ids()
    assert ids["Heart Me"] == 7934
    assert catalog.diamond_count(7934) == 1
    assert catalog.diamond_count(gift_name="Rose") == 1
    results = catalog.search("heart")
    assert results == [{"name": "Heart Me", "id": 7934, "diamond_count": 1}]


def test_load_backup_ignores_bad_lines(catalog, settings):
    path = Path(settings.gift_id_pathfile_backup)
    path.write_text("[7934] -> Heart Me -> (DIAMOND: 1)\ncorrupt line\n", encoding="UTF-8")
    assert catalog.load_backup() == {7934: {"name": "Heart Me", "diamond_count": 1}}


def test_generate_gift_id_writes_files(catalog, settings):
    payload = {
        "gifts": [
            {"id": 1, "name": "Rose", "diamond_count": 1},
            {"id": 2, "name": "Heart Me", "diamond_count": 5},
        ]
    }
    result = asyncio.run(catalog.generate_gift_id(payload))
    assert result["count"] == 2
    with Path(settings.gift_id_pathfile).open(encoding="UTF-8") as f:
        assert json.load(f) == {"Rose": 1, "Heart Me": 2}
    with Path(settings.gift_id_pathfile_backup).open(encoding="UTF-8") as f:
        backup = f.read()
    assert "[1] -> Rose -> (DIAMOND: 1)" in backup
    assert "[2] -> Heart Me -> (DIAMOND: 5)" in backup


def test_missing_files_are_empty(tmp_path, settings):
    from moon_gift.config import Settings

    s = Settings(
        gift_id_pathfile=str(tmp_path / "missing.json"),
        gift_id_pathfile_backup=str(tmp_path / "missing.txt"),
    )
    catalog = GiftCatalog(s)
    assert catalog.load_gift_ids() == {}
    assert catalog.load_backup() == {}
