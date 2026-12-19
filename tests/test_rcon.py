from __future__ import annotations

from typing import ClassVar

import pytest

from moon_gift.errors import RconError
from moon_gift.rcon_client import RconClient


class FakeRcon:
    fail_times: ClassVar[int] = 0
    calls: ClassVar[list[str]] = []

    def __init__(self, host, password, port=25575, timeout=5):
        self.host = host
        self.password = password
        self.connected = False

    def connect(self):
        self.connected = True
        return self

    def disconnect(self):
        self.connected = False

    def command(self, command):
        if FakeRcon.fail_times > 0:
            FakeRcon.fail_times -= 1
            raise ConnectionError("connection lost")
        FakeRcon.calls.append(command)
        return "ok"


def test_dry_run_does_not_touch_server():
    client = RconClient(dry_run=True)
    assert client.command("say hello") == "[DRY-RUN] say hello"


def test_command_and_retry(monkeypatch):
    FakeRcon.fail_times = 1
    FakeRcon.calls = []
    monkeypatch.setattr("moon_gift.rcon_client.mcrcon.MCRcon", FakeRcon)
    client = RconClient(retries=2, backoff_base=0)
    client._sleep = lambda _seconds: None
    assert client.command("say hello") == "ok"
    assert FakeRcon.calls == ["say hello"]


def test_command_raises_after_retries(monkeypatch):
    FakeRcon.fail_times = 5
    monkeypatch.setattr("moon_gift.rcon_client.mcrcon.MCRcon", FakeRcon)
    client = RconClient(retries=1, backoff_base=0)
    client._sleep = lambda _seconds: None
    with pytest.raises(RconError):
        client.command("say hello")


def test_repr_hides_password():
    client = RconClient(password="topsecret")
    assert "topsecret" not in repr(client)
    assert "topsecret" not in str(client)
