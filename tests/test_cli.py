from __future__ import annotations

import json

from click.testing import CliRunner

from moon_gift.cli import cli


def make_settings(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "tiktok_username": "tester",
                "gift_id_pathfile": str(tmp_path / "gift_id.json"),
                "gift_id_pathfile_backup": str(tmp_path / "backup.txt"),
                "rules_pathfile": str(tmp_path / "rules.json"),
                "log_dir": str(tmp_path / "logs"),
                "rate_limit_per_second": 1000,
                "rcon": {"host": "127.0.0.1", "port": 25575, "password": "x", "timeout": 1},
            }
        ),
        encoding="UTF-8",
    )
    (tmp_path / "gift_id.json").write_text('{"Heart Me": 7934}', encoding="UTF-8")
    (tmp_path / "backup.txt").write_text("[7934] -> Heart Me -> (DIAMOND: 1)\n", encoding="UTF-8")
    return path


def test_cli_settings_and_rules_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("MOON_GIFT_SETTINGS", str(make_settings(tmp_path)))
    runner = CliRunner()

    result = runner.invoke(cli, ["settings", "show"])
    assert result.exit_code == 0, result.output
    assert "***" in result.output
    assert "x" not in json.loads(result.output)["rcon"]["password"]

    result = runner.invoke(
        cli, ["rules", "add", "--gift", "Heart Me", "--command", "give @p apple {amount}"]
    )
    assert result.exit_code == 0, result.output
    rule = json.loads(result.output)
    assert rule["gift_name"] == "Heart Me"

    result = runner.invoke(cli, ["rules", "list"])
    assert result.exit_code == 0
    assert len(json.loads(result.output)) == 1

    result = runner.invoke(cli, ["simulate", "--gift", "Heart Me", "--count", "2", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["results"][0]["command"] == "give @p apple 2"

    result = runner.invoke(cli, ["rules", "toggle", rule["id"]])
    assert result.exit_code == 0
    assert json.loads(result.output)["enabled"] is False

    result = runner.invoke(cli, ["rules", "remove", rule["id"]])
    assert result.exit_code == 0

    result = runner.invoke(cli, ["gifts", "list", "--search", "heart"])
    assert result.exit_code == 0
    assert "Heart Me" in result.output


def test_cli_rcon_rejects_dangerous_command(tmp_path, monkeypatch):
    monkeypatch.setenv("MOON_GIFT_SETTINGS", str(make_settings(tmp_path)))
    result = CliRunner().invoke(cli, ["rcon", "test", "op hacker"])
    assert result.exit_code != 0
