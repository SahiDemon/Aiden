import json
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.live as live_api
from src.api.access_control import AccessControlMiddleware, AccessPolicy
from test_live_session import FakeGemini


def build_app(**policy):
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=AccessPolicy(**policy))
    app.include_router(live_api.router)
    return app


@pytest.fixture(autouse=True)
def reset(monkeypatch, tmp_path):
    live_api._active = None
    monkeypatch.setattr(live_api, "_budget", lambda: live_api.DailyBudget(2.0, tmp_path / "u.json"))
    yield
    live_api._active = None


def fake_connect(gem):
    @asynccontextmanager
    async def connect(model, config):
        yield gem

    return lambda: connect


def test_status_endpoint_shape():
    data = TestClient(build_app(), client=("127.0.0.1", 5000)).get("/api/v1/live/status").json()
    assert data["model"] and any(v["name"] == "Fola" for v in data["voices"]) and "budget" in data


def test_tunnel_websocket_without_credentials_is_rejected():
    client = TestClient(build_app(auth_token="s3cret"))
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/live/ws", headers={"Cf-Connecting-Ip": "1.2.3.4"}):
            pass


def test_tunnel_websocket_with_token_is_accepted(monkeypatch):
    monkeypatch.setattr(live_api, "make_connect_factory", fake_connect(FakeGemini([])))
    client = TestClient(build_app(auth_token="s3cret"))
    with client.websocket_connect("/api/v1/live/ws?token=s3cret", headers={"Cf-Connecting-Ip": "1.2.3.4"}) as ws:
        ws.send_text(json.dumps({"type": "start"}))
        seen = [json.loads(ws.receive_text())["type"] for _ in range(2)]
        assert "state" in seen
        ws.send_text(json.dumps({"type": "stop"}))


def test_foreign_origin_is_rejected():
    client = TestClient(build_app(), client=("127.0.0.1", 5000))
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/live/ws", headers={"Origin": "https://evil.example"}):
            pass


def test_only_one_live_session_at_a_time(monkeypatch):
    monkeypatch.setattr(live_api, "make_connect_factory", fake_connect(FakeGemini([])))
    client = TestClient(build_app(), client=("127.0.0.1", 5000))
    with client.websocket_connect("/api/v1/live/ws") as one:
        one.send_text(json.dumps({"type": "start"}))
        one.receive_text()
        with client.websocket_connect("/api/v1/live/ws") as two:
            two.send_text(json.dumps({"type": "start"}))
            assert json.loads(two.receive_text())["code"] == "busy"
        one.send_text(json.dumps({"type": "stop"}))


def test_disabled_flag_refuses(monkeypatch):
    monkeypatch.setattr(live_api.get_settings().live, "enabled", False)
    client = TestClient(build_app(), client=("127.0.0.1", 5000))
    with client.websocket_connect("/api/v1/live/ws") as ws:
        assert json.loads(ws.receive_text())["code"] == "disabled"


def test_dns_rebinding_origin_matching_host_is_rejected():
    client = TestClient(build_app(), client=("127.0.0.1", 5000))
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/live/ws", headers={"Origin": "http://evil.example:5000", "Host": "evil.example:5000"}):
            pass


def test_localhost_origin_allowed_and_ts_net_only_when_explicitly_configured(monkeypatch):
    assert live_api.origin_allowed("http://localhost:5000", {})
    # A Funnel page on any *.ts.net host must not pass, even if the victim's tailscale adds a login header.
    assert not live_api.origin_allowed("https://attacker.ts.net", {"tailscale-user-login": "me@example.com"})
    monkeypatch.setattr(live_api.get_settings().live, "allowed_origins", "https://my-pc.tail1234.ts.net")
    assert live_api.origin_allowed("https://my-pc.tail1234.ts.net", {})
    assert not live_api.origin_allowed("https://attacker.ts.net", {})


def test_tunnel_http_status_without_credentials_is_403_and_with_token_ok():
    client = TestClient(build_app(auth_token="s3cret"), client=("127.0.0.1", 5000))
    tunnel = {"Cf-Connecting-Ip": "203.0.113.5", "Cf-Ray": "abc"}
    assert client.get("/api/v1/live/status", headers=tunnel).status_code == 403
    assert client.get("/api/v1/live/status", headers={**tunnel, "Authorization": "Bearer nope"}).status_code == 403
    assert client.get("/api/v1/live/status", headers={**tunnel, "Authorization": "Bearer s3cret"}).status_code == 200


def test_tunnel_websocket_is_403_when_remote_access_unconfigured():
    client = TestClient(build_app(), client=("127.0.0.1", 5000))
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/live/ws", headers={"Cf-Ray": "abc"}):
            pass


def test_origin_uses_actual_listening_port_not_headers():
    assert live_api.origin_allowed("http://127.0.0.1:5056", {}, server_port=5056)
    assert not live_api.origin_allowed("http://127.0.0.1:5056", {}, server_port=6000)
