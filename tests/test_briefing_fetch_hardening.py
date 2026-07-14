"""Regression coverage for briefing feed SSRF and Markdown URL handling."""

import ipaddress

import httpx
import pytest

from services.briefing import fetcher, security


_PUBLIC_IP = ipaddress.ip_address("93.184.216.34")


def _use_fake_transport(monkeypatch, handler):
    pinned = []

    def factory(ip, **_kwargs):
        pinned.append(ip)
        return httpx.MockTransport(handler)

    monkeypatch.setattr(fetcher, "_PinnedTransport", factory)
    return pinned


def test_feed_redirect_to_loopback_is_refused(monkeypatch):
    requested = []
    monkeypatch.setattr(
        security,
        "_resolve_hostname_ips",
        lambda _hostname: [_PUBLIC_IP],
    )

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1:7000/internal"},
        )

    pinned = _use_fake_transport(monkeypatch, handler)

    with pytest.raises(ValueError, match="non-public"):
        fetcher._fetch_bytes("https://feeds.example.test/rss")

    assert requested == ["https://feeds.example.test/rss"]
    assert pinned == [_PUBLIC_IP]


def test_feed_hostname_with_any_private_dns_answer_is_refused(monkeypatch):
    monkeypatch.setattr(
        security,
        "_resolve_hostname_ips",
        lambda _hostname: [_PUBLIC_IP, ipaddress.ip_address("10.0.0.8")],
    )

    def should_not_connect(_ip, **_kwargs):
        raise AssertionError("transport created for a private DNS answer")

    monkeypatch.setattr(fetcher, "_PinnedTransport", should_not_connect)

    with pytest.raises(ValueError, match="non-public"):
        fetcher._fetch_bytes("https://feeds.example.test/rss")


def test_public_feed_fetches_through_transport_pinned_to_fake_dns(monkeypatch):
    raw = b"<?xml version='1.0'?><rss><channel><title>News</title></channel></rss>"
    monkeypatch.setattr(
        security,
        "_resolve_hostname_ips",
        lambda _hostname: [_PUBLIC_IP],
    )

    def handler(request):
        assert str(request.url) == "https://feeds.example.test/rss"
        assert request.headers["host"] == "feeds.example.test"
        return httpx.Response(200, content=raw)

    pinned = _use_fake_transport(monkeypatch, handler)

    assert fetcher._fetch_bytes("https://feeds.example.test/rss") == raw
    assert pinned == [_PUBLIC_IP]


def test_pinned_backend_ignores_request_hostname(monkeypatch):
    captured = {}

    class StubBackend:
        def connect_tcp(
            self,
            host,
            port,
            timeout=None,
            local_address=None,
            socket_options=None,
        ):
            captured.update(host=host, port=port)
            return object()

    backend = fetcher._PinnedBackend(_PUBLIC_IP)
    monkeypatch.setattr(backend, "_real", StubBackend())

    backend.connect_tcp("feeds.example.test", 443)

    assert captured == {"host": str(_PUBLIC_IP), "port": 443}


def test_markdown_url_sanitizer_percent_encodes_space_and_closing_parenthesis():
    result = security.sanitize_url_for_md(
        "https://example.test/a path?q=value)tail"
    )

    assert result == "https://example.test/a%20path?q=value%29tail"
    assert "%29" in result
    assert "a%29path" not in result
