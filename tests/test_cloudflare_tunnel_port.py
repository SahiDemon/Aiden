import pytest

from src import main


def test_tunnel_port_uses_the_configured_port_when_free(monkeypatch):
    monkeypatch.setattr(main, "_port_can_be_bound", lambda _port: True)
    assert main._pick_cloudflare_metrics_port(20240) == 20240


def test_tunnel_port_skips_ports_windows_has_reserved(monkeypatch):
    monkeypatch.setattr(main, "_port_can_be_bound", lambda port: not 20183 <= port <= 20282)
    assert main._pick_cloudflare_metrics_port(20240) == main._CLOUDFLARE_FALLBACK_PORTS[0]


@pytest.mark.asyncio
async def test_tunnel_port_fallback_connector_is_found_again(monkeypatch):
    fallback = main._CLOUDFLARE_FALLBACK_PORTS[-1]

    async def ready(port):
        return port == fallback

    monkeypatch.setattr(main, "_cloudflare_tunnel_is_ready", ready)
    assert await main._find_ready_cloudflare_tunnel(20240) == fallback


def test_tunnel_port_check_rejects_a_port_already_in_use():
    import socket

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        assert not main._port_can_be_bound(taken.getsockname()[1])
