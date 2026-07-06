import httpx
import pytest


@pytest.mark.asyncio
async def test_client_sends_bearer_token_and_uses_default_base_url(monkeypatch):
    from tui.client import ConnectionStatus, SntnlClient

    monkeypatch.delenv("SNTNL_URL", raising=False)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"ok": True})

    client = SntnlClient(token="ody_secret", transport=httpx.MockTransport(handler))
    result = await client.get_state()

    assert client.base_url == "http://127.0.0.1:7000"
    assert result.status is ConnectionStatus.LIVE
    assert result.data == {"ok": True}
    assert result.latency_ms >= 0
    assert seen == {
        "url": "http://127.0.0.1:7000/api/sntnl/state",
        "auth": "Bearer ody_secret",
    }


@pytest.mark.asyncio
async def test_client_fetches_brain_search_quotes_and_queues_brief():
    from tui.client import ConnectionStatus, SntnlClient

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.url.path == "/api/sntnl/brain/search":
            return httpx.Response(200, json={"query": request.url.params.get("q"), "results": []})
        if request.url.path == "/api/market/quotes":
            return httpx.Response(200, json={"quotes": [{"symbol": "AAPL"}]})
        if request.url.path == "/api/sntnl/brief/run":
            return httpx.Response(200, json={"status": "ok", "note_id": "note-1"})
        return httpx.Response(404)

    client = SntnlClient(base_url="http://unit.test", token="ody_secret", transport=httpx.MockTransport(handler))

    brain = await client.search_brain("daily brief")
    quotes = await client.get_market_quotes()
    brief = await client.run_brief()

    assert brain.status is ConnectionStatus.LIVE
    assert brain.data == {"query": "daily brief", "results": []}
    assert quotes.status is ConnectionStatus.LIVE
    assert quotes.data == {"quotes": [{"symbol": "AAPL"}]}
    assert brief.status is ConnectionStatus.LIVE
    assert brief.data == {"status": "ok", "note_id": "note-1"}
    assert seen == [
        ("GET", "http://unit.test/api/sntnl/brain/search?q=daily+brief"),
        ("GET", "http://unit.test/api/market/quotes"),
        ("POST", "http://unit.test/api/sntnl/brief/run"),
    ]


@pytest.mark.asyncio
async def test_client_maps_401_and_403_to_auth_needed():
    from tui.client import AUTH_GUIDANCE, ConnectionStatus, SntnlClient

    for code in (401, 403):
        client = SntnlClient(
            base_url="http://unit.test",
            token="ody_secret",
            transport=httpx.MockTransport(lambda _request: httpx.Response(code, json={"error": "no"})),
        )

        result = await client.get_snapshot()

        assert result.status is ConnectionStatus.AUTH_NEEDED
        assert result.data is None
        assert AUTH_GUIDANCE in result.message


@pytest.mark.asyncio
async def test_client_maps_connection_errors_to_offline_with_backoff():
    from tui.client import ConnectionStatus, SntnlClient

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    client = SntnlClient(base_url="http://unit.test", transport=httpx.MockTransport(handler))

    first = await client.get_snapshot()
    second = await client.get_snapshot()

    assert first.status is ConnectionStatus.OFFLINE
    assert second.status is ConnectionStatus.OFFLINE
    assert first.retry_after_s == pytest.approx(1.5)
    assert second.retry_after_s == pytest.approx(3.0)
    assert "down" in second.message


@pytest.mark.asyncio
async def test_client_resets_retry_backoff_after_success():
    from tui.client import ConnectionStatus, SntnlClient

    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(200, json={"available": True})

    client = SntnlClient(base_url="http://unit.test", transport=httpx.MockTransport(handler))

    offline = await client.get_snapshot()
    live = await client.get_snapshot()

    assert offline.status is ConnectionStatus.OFFLINE
    assert offline.retry_after_s == pytest.approx(1.5)
    assert live.status is ConnectionStatus.LIVE
    assert live.retry_after_s == 0.0
    assert client.retry_after_s == 0.0


def test_token_file_warns_when_group_or_world_readable(tmp_path, monkeypatch, capsys):
    from tui.client import load_token

    monkeypatch.delenv("SNTNL_TOKEN", raising=False)
    token_path = tmp_path / "token"
    token_path.write_text("ody_file_token\n", encoding="utf-8")
    token_path.chmod(0o644)

    assert load_token(token_path=token_path) == "ody_file_token"

    err = capsys.readouterr().err
    assert str(token_path) in err
    assert "group/world-readable" in err


def test_client_does_not_import_server_app():
    from pathlib import Path

    source = Path("tui/client.py").read_text(encoding="utf-8")

    assert "import app" not in source
    assert "from app" not in source
    assert "from routes" not in source
    assert "from core" not in source
