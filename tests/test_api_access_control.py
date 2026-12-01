import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from src.api.access_control import AccessControlMiddleware, AccessPolicy


def build_app(**policy_kwargs) -> FastAPI:
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=AccessPolicy(**policy_kwargs))

    @app.get("/api/v1/health")
    async def health():
        return {"ok": True}

    @app.post("/api/v1/esp32/control")
    async def control():
        return {"done": True}

    return app


async def call(app, path="/api/v1/esp32/control", headers=None, client=("127.0.0.1", 1234)):
    transport = httpx.ASGITransport(app=app, client=client)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        return await http.post(path, headers=headers or {})


@pytest.mark.asyncio
async def test_access_local_loopback_allowed_without_token():
    response = await call(build_app())
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_access_tailscale_peer_allowed_without_token():
    response = await call(build_app(), client=("100.101.102.103", 1))
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_access_tunnel_request_blocked_when_unconfigured():
    response = await call(build_app(), headers={"Cf-Connecting-Ip": "203.0.113.5"})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_access_tunnel_request_blocked_with_wrong_token():
    app = build_app(auth_token="s3cret")
    response = await call(app, headers={"Cf-Ray": "abc", "Authorization": "Bearer nope"})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_access_tunnel_request_allowed_with_token():
    app = build_app(auth_token="s3cret")
    response = await call(app, headers={"Cf-Ray": "abc", "Authorization": "Bearer s3cret"})
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_access_public_peer_blocked_without_token():
    response = await call(build_app(auth_token="s3cret"), client=("198.51.100.7", 1))
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_access_forged_cloudflare_jwt_rejected():
    app = build_app(cf_team_domain="example.cloudflareaccess.com", cf_aud="aud")
    response = await call(app, headers={"Cf-Ray": "abc", "Cf-Access-Jwt-Assertion": "not.a.jwt"})
    assert response.status_code == 403


@pytest.mark.parametrize(
    "issued_offset, lifetime, expected",
    [
        (61, 3600, 200),  # this PC's clock runs a minute behind Cloudflare
        (600, 3600, 403),  # issued far in the future
        (-3600, 3000, 403),  # expired ten minutes ago
    ],
)
@pytest.mark.asyncio
async def test_access_cloudflare_jwt_clock_skew(issued_offset, lifetime, expected):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issued = int(time.time()) + issued_offset
    token = jwt.encode(
        {
            "iss": "https://example.cloudflareaccess.com",
            "aud": "aud",
            "iat": issued,
            "nbf": issued,
            "exp": issued + lifetime,
        },
        key,
        algorithm="RS256",
    )
    policy = AccessPolicy(cf_team_domain="example.cloudflareaccess.com", cf_aud="aud")
    # Stand in for the remote JWKS endpoint.
    policy._jwks_client = SimpleNamespace(
        get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
    )
    policy._jwks_loaded_at = time.time()
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=policy)

    @app.post("/api/v1/esp32/control")
    async def control():
        return {"done": True}

    response = await call(app, headers={"Cf-Ray": "abc", "Cf-Access-Jwt-Assertion": token})
    assert response.status_code == expected


@pytest.mark.asyncio
async def test_access_health_open_for_tunnel_probe():
    transport = httpx.ASGITransport(app=build_app(), client=("127.0.0.1", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.get("/api/v1/health", headers={"Cf-Ray": "abc"})
    assert response.status_code == 200


# ---- rate limiting and audit ---------------------------------------------------

@pytest.mark.asyncio
async def test_remote_message_flood_is_rate_limited_but_local_is_not(monkeypatch):
    monkeypatch.setattr("src.api.access_control.audit", lambda *a, **k: None)
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=AccessPolicy(auth_token="s3cret"))

    @app.post("/api/v1/conversation/message")
    async def message():
        return {"ok": True}

    async def post(client, headers):
        transport = httpx.ASGITransport(app=app, client=client)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            return [(await http.post("/api/v1/conversation/message", headers=headers)).status_code for _ in range(32)]

    remote = await post(("203.0.113.9", 1), {"Cf-Ray": "x", "Authorization": "Bearer s3cret"})
    assert remote[:30] == [200] * 30 and remote[30:] == [429, 429]
    local = await post(("127.0.0.1", 1), {})
    assert set(local) == {200}


@pytest.mark.asyncio
async def test_blocked_requests_are_audited(monkeypatch):
    seen = []
    monkeypatch.setattr("src.api.access_control.audit", lambda event, **fields: seen.append((event, fields)))
    response = await call(build_app(), headers={"Cf-Connecting-Ip": "203.0.113.5"})
    assert response.status_code == 403
    assert seen and seen[0][0] == "blocked" and seen[0][1]["caller"] == "203.0.113.5"
