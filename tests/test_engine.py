from __future__ import annotations

import asyncio
import json

import pytest

from moon_gift.app import GiftService


@pytest.fixture
def service(tmp_path, catalog, monkeypatch):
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
        "plugin_state_pathfile": str(tmp_path / "plugins.json"),
        "rate_limit_per_second": 1000,
        "rcon": {"host": "127.0.0.1", "port": 25575, "password": "x", "timeout": 1},
    }
    settings_path.write_text(json.dumps(settings), encoding="UTF-8")
    return GiftService(settings_path, dry_run=True)


def test_simulate_no_rule(service):
    result = asyncio.run(service.simulate("Heart Me", quantity=1, username="alice"))
    assert result.status == "no_rule"
    assert result.results[0].status == "no_rule"


def test_simulate_executes_rule_and_updates_counters(service):
    from moon_gift.models import Rule

    service.store.create(Rule(gift_name="Heart Me", command="give {player} apple {amount}"))
    result = asyncio.run(service.simulate("Heart Me", quantity=2, username="alice"))
    assert result.status == "dry_run"
    assert result.results[0].command == "give @p apple 2"
    assert service.engine.counters["gifts_received"] == 1
    assert service.engine.counters["commands_sent"] == 1


def test_invalid_rule_command_is_skipped(service):
    from moon_gift.errors import CommandError
    from moon_gift.models import Rule

    with pytest.raises(CommandError):
        service.store.create(Rule(gift_name="Rose", command="stop"))


def test_handle_gift_enqueues_and_worker_processes(service):
    from moon_gift.models import Rule

    service.store.create(Rule(gift_name="Heart Me", command="say hi {username}"))

    class FakeGift:
        name = "Heart Me"
        id = 7934
        diamond_count = 1

    class FakeUser:
        unique_id = "bob"
        is_bot = False

    class FakeRaw:
        gift = FakeGift()
        user = FakeUser()
        repeat_count = 1

    async def run():
        service.engine._set_status("live")
        queue = service.engine._ensure_queue()
        service.engine._worker_task = asyncio.create_task(service.engine._worker(queue))
        await service.engine.handle_gift(FakeRaw())
        await queue.join()
        await service.engine.stop()

    asyncio.run(run())
    assert service.engine.counters["gifts_received"] == 1
    assert service.engine.counters["commands_sent"] == 1


def test_engine_start_with_fake_client(service):
    class FakeClient:
        def __init__(self, username):
            self.username = username
            self.handlers = {}
            self.disconnected = False

        def on(self, name):
            def decorator(fn):
                self.handlers[name] = fn
                return fn

            return decorator

        async def connect(self):
            return None

        async def disconnect(self):
            self.disconnected = True

    async def run():
        service.engine.client_factory = lambda username: FakeClient(username)
        state = await service.engine.start("someone")
        assert state == "live"
        assert service.engine.status == "live"
        await service.engine.stop()
        assert service.engine.status == "idle"

    asyncio.run(run())


def test_engine_start_uses_event_class_and_nonblocking_start(service):
    """Regresi: TikTokLive v7 minta kelas event (bukan string 'gift') dan
    client.start() non-blocking (client.connect() menunggu live selesai)."""

    class _FakeGiftEvent:
        @classmethod
        def get_type(cls):
            return "GiftEvent"

    class V7FakeClient:
        gift_event_type = _FakeGiftEvent

        def __init__(self, username):
            self.username = username
            self.handlers = {}
            self.disconnected = False
            self.loop_task = None

        def on(self, event):
            if not hasattr(event, "get_type"):
                raise AttributeError("'str' object has no attribute 'get_type'")

            def decorator(fn):
                self.handlers[event.get_type()] = fn
                return fn

            return decorator

        async def start(self):
            async def heartbeat():
                await asyncio.Event().wait()

            self.loop_task = asyncio.create_task(heartbeat())
            return self.loop_task

        async def connect(self):
            raise AssertionError("connect() blocking tidak boleh dipakai")

        async def disconnect(self):
            self.disconnected = True
            if self.loop_task is not None:
                self.loop_task.cancel()

    holder = {}

    def factory(username):
        client = V7FakeClient(username)
        holder["client"] = client
        return client

    async def run():
        service.engine.client_factory = factory
        state = await service.engine.start("someone")
        assert state == "live"
        assert service.engine.status == "live"
        assert "GiftEvent" in holder["client"].handlers
        assert service.engine._client_task is holder["client"].loop_task
        assert service.engine._worker_task is not None
        await service.engine.stop()
        assert service.engine.status == "idle"
        assert holder["client"].disconnected is True
        assert service.engine._client is None
        assert service.engine._worker_task is None

    asyncio.run(run())


def test_engine_start_failure_cleans_up_client_and_worker(service):
    from moon_gift.errors import EngineError

    class FailingClient:
        def on(self, event):
            def decorator(fn):
                return fn

            return decorator

        async def start(self):
            raise RuntimeError("user sedang tidak live")

        async def disconnect(self):
            return None

    async def run():
        service.engine.client_factory = lambda username: FailingClient()
        with pytest.raises(EngineError):
            await service.engine.start("someone")
        assert service.engine.status == "error"
        assert service.engine._client is None
        assert service.engine._worker_task is None
        assert service.engine._queue is None
        await service.engine.stop()
        assert service.engine.status == "idle"

    asyncio.run(run())


def test_engine_start_without_username_raises(service):
    from moon_gift.errors import EngineError

    service.engine.settings.tiktok_username = ""
    with pytest.raises(EngineError):
        asyncio.run(service.engine.start())
