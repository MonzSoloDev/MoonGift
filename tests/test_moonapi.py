from __future__ import annotations

import httpx
import pytest

from config import MoonAPIConfig
from errors import MoonAPIError
from services.moonapi_client import MoonAPIClient


def _transport(handler):
    return httpx.MockTransport(handler)


def test_mock_fallback_when_inactive():
    client = MoonAPIClient(MoonAPIConfig())
    for result in (
        client.health_check(),
        client.request("GET", "/apa"),
        client.send_event("gift", {"gift": "Rose"}),
    ):
        assert result["ok"] is True
        assert result["mock"] is True
        assert result["active"] is False


def test_active_health_and_auth_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"status": "ok"})

    cfg = MoonAPIConfig(
        aktif=True,
        url_dasar="http://moonapi.test",
        kunci_api="rahasia",
        jalur_health="/health",
        jalur_event="/events",
        percobaan_ulang=0,
    )
    client = MoonAPIClient(cfg, transport=_transport(handler))
    result = client.health_check()
    assert result["ok"] is True and result["mock"] is False
    assert result["data"] == {"status": "ok"}
    assert seen["auth"] == "Bearer rahasia"
    assert seen["url"] == "http://moonapi.test/health"


def test_active_health_without_path_not_configured():
    cfg = MoonAPIConfig(aktif=True, url_dasar="http://moonapi.test")
    client = MoonAPIClient(cfg, transport=_transport(lambda r: httpx.Response(200)))
    result = client.health_check()
    assert result["ok"] is False
    assert result["configured"] is False


def test_send_event_posts_payload():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = request.content
        return httpx.Response(200, json={"accepted": True})

    cfg = MoonAPIConfig(
        aktif=True,
        url_dasar="http://moonapi.test",
        jalur_event="/events",
        percobaan_ulang=0,
    )
    client = MoonAPIClient(cfg, transport=_transport(handler))
    result = client.send_event("gift", {"name": "Rose"})
    assert result["ok"] is True and result["action"] == "send"
    assert seen["method"] == "POST" and seen["path"] == "/events"
    assert b'"event":"gift"' in seen["body"] or b'"event": "gift"' in seen["body"]


def test_retry_on_server_error_then_success():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="sibuk")
        return httpx.Response(200, json={"ok": 1})

    cfg = MoonAPIConfig(
        aktif=True,
        url_dasar="http://moonapi.test",
        percobaan_ulang=2,
        jeda_retry=0,
    )
    client = MoonAPIClient(cfg, transport=_transport(handler))
    result = client.request("GET", "/resource")
    assert result["ok"] is True
    assert calls["n"] == 3


def test_error_after_retries_and_validation():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, text="rusak")

    cfg = MoonAPIConfig(aktif=True, url_dasar="http://moonapi.test", percobaan_ulang=1, jeda_retry=0)
    client = MoonAPIClient(cfg, transport=_transport(handler))
    with pytest.raises(MoonAPIError):
        client.request("GET", "/x")
    assert calls["n"] == 2

    with pytest.raises(MoonAPIError):
        client.request("GET", "tanpa-slash")
    with pytest.raises(MoonAPIError):
        client.request("GET", "/../escape")
    with pytest.raises(MoonAPIError):
        client.request("TRACE", "/x")
    with pytest.raises(MoonAPIError):
        client.send_event("")
