import hashlib
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cbor2
import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from src.api.passkeys import PasskeyError, PasskeyService
from src.execution.remote_confirmation import RemoteConfirmations

RP = "aiden.example.com"
ORIGIN = f"https://{RP}"
SHUTDOWN = {"type": "system_command", "params": {"action": "shutdown"}}


def b64(data: bytes) -> str:
    from webauthn.helpers import bytes_to_base64url

    return bytes_to_base64url(data)


def unb64(value: str) -> bytes:
    from webauthn.helpers import base64url_to_bytes

    return base64url_to_bytes(value)


class SoftAuthenticator:
    """A tiny software passkey, so the real verification code is exercised end to end."""

    def __init__(self, rp_id=RP, origin=ORIGIN):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.rp_hash = hashlib.sha256(rp_id.encode()).digest()
        self.origin = origin
        self.counter = 0

    def _client(self, kind, challenge_b64, origin=None):
        return json.dumps({"type": kind, "challenge": challenge_b64, "origin": origin or self.origin}).encode()

    def register(self, options):
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})
        auth = self.rp_hash + bytes([0x45]) + (0).to_bytes(4, "big") + bytes(16) + len(self.cred_id).to_bytes(2, "big") + self.cred_id + cose
        client = self._client("webauthn.create", options["challenge"])
        return {
            "id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key", "clientExtensionResults": {},
            "response": {"clientDataJSON": b64(client), "attestationObject": b64(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth}))},
        }

    def assert_(self, options, flags=0x05, challenge=None, origin=None):
        self.counter += 1
        auth = self.rp_hash + bytes([flags]) + self.counter.to_bytes(4, "big")
        client = self._client("webauthn.get", challenge or options["challenge"], origin)
        signature = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key", "clientExtensionResults": {},
            "response": {"clientDataJSON": b64(client), "authenticatorData": b64(auth), "signature": b64(signature), "userHandle": None},
        }


def make_service(tmp_path, clock=None, **kwargs):
    return PasskeyService(path=tmp_path / "passkeys.json", rp_id=RP, clock=clock or (lambda: 0.0), **kwargs)


def enrol(service, authenticator=None):
    authenticator = authenticator or SoftAuthenticator()
    code = service.create_pairing_code()["code"]
    begun = service.begin_registration(code)
    service.finish_registration(begun["session"], authenticator.register(begun["options"]), "Test phone")
    return authenticator


def test_pairing_code_is_single_use_and_wrong_guesses_burn_it(tmp_path):
    service = make_service(tmp_path)
    code = service.create_pairing_code()["code"]
    service.begin_registration(code)
    with pytest.raises(PasskeyError):  # already used
        service.begin_registration(code)

    code = service.create_pairing_code()["code"]
    for _ in range(5):
        with pytest.raises(PasskeyError):
            service.begin_registration("00000000" if code != "00000000" else "11111111")
    with pytest.raises(PasskeyError):  # too many wrong guesses: even the right code is dead
        service.begin_registration(code)


def test_pairing_code_expires(tmp_path):
    now = [0.0]
    service = make_service(tmp_path, clock=lambda: now[0])
    code = service.create_pairing_code()["code"]
    now[0] = 301
    with pytest.raises(PasskeyError):
        service.begin_registration(code)


def test_register_then_verify_assertion(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    assert service.enrolled and service.public_credentials()[0]["name"] == "Test phone"
    options = service.begin_assertion("c1")
    service.verify_assertion("c1", phone.assert_(options))  # no exception


def test_assertion_challenge_is_single_use(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    options = service.begin_assertion("c1")
    response = phone.assert_(options)
    service.verify_assertion("c1", response)
    with pytest.raises(PasskeyError):  # replaying the same response must fail
        service.verify_assertion("c1", response)


def test_assertion_for_another_confirmation_is_rejected(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    options = service.begin_assertion("c1")
    with pytest.raises(PasskeyError):
        service.verify_assertion("c2", phone.assert_(options))


def test_unregistered_key_is_rejected(tmp_path):
    service = make_service(tmp_path)
    enrol(service)
    options = service.begin_assertion("c1")
    with pytest.raises(PasskeyError):
        service.verify_assertion("c1", SoftAuthenticator().assert_(options))


def test_assertion_without_user_verification_is_rejected(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    options = service.begin_assertion("c1")
    with pytest.raises(PasskeyError):
        service.verify_assertion("c1", phone.assert_(options, flags=0x01))  # presence only, no fingerprint/face


def test_assertion_from_wrong_origin_is_rejected(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    options = service.begin_assertion("c1")
    with pytest.raises(PasskeyError):
        service.verify_assertion("c1", phone.assert_(options, origin="https://evil.example"))


def test_grant_window_expires_and_is_revocable(tmp_path):
    now = [0.0]
    service = make_service(tmp_path, clock=lambda: now[0], grant_seconds=600)
    token = service.issue_grant()
    assert service.grant_remaining(token) == 600
    assert service.grant_remaining("not-a-token") == 0
    assert service.grant_remaining(None) == 0
    now[0] = 601
    assert service.grant_remaining(token) == 0
    token = service.issue_grant()
    service.revoke_grants()
    assert service.grant_remaining(token) == 0


def test_removing_last_passkey_ends_standing_grants(tmp_path):
    service = make_service(tmp_path)
    phone = enrol(service)
    token = service.issue_grant()
    service.remove(b64(phone.cred_id))
    assert not service.enrolled and service.grant_remaining(token) == 0


# ---- routes ------------------------------------------------------------------

async def call(monkeypatch, service, method, path, client=("127.0.0.1", 1), headers=None, json_body=None):
    import src.api.passkeys as passkeys
    import src.api.server as server

    monkeypatch.setattr(passkeys, "_service", service)
    transport = httpx.ASGITransport(app=server.app, client=client)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        return await http.request(method, path, headers=headers or {}, json=json_body)


REMOTE = {"client": ("100.64.1.2", 1), "headers": {"Tailscale-User-Login": "me@example.com"}}


@pytest.mark.asyncio
async def test_only_the_pc_can_mint_a_pairing_code(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    remote = await call(monkeypatch, service, "POST", "/api/v1/passkeys/pairing-code", **REMOTE)
    local = await call(monkeypatch, service, "POST", "/api/v1/passkeys/pairing-code")
    assert remote.status_code == 403
    assert local.status_code == 200 and len(local.json()["code"]) == 8


@pytest.mark.asyncio
async def test_remote_approval_needs_a_passkey_and_opens_the_window(tmp_path, monkeypatch):
    import src.execution.command_executor as executor_module
    import src.execution.remote_confirmation as confirmations
    import src.core.assistant as assistant_module

    service = make_service(tmp_path)
    phone = enrol(service)
    store = RemoteConfirmations()
    monkeypatch.setattr(confirmations, "_store", store)
    executor = SimpleNamespace(execute_multiple=AsyncMock(return_value=[{"success": True}]))
    monkeypatch.setattr(executor_module, "get_command_executor", lambda: executor)

    async def get_assistant():
        return SimpleNamespace(_broadcast_assistant_message=AsyncMock())

    monkeypatch.setattr(assistant_module, "get_assistant", get_assistant)
    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", AsyncMock())
    pending = store.add([(SHUTDOWN, "shutdown the PC")])
    url = f"/api/v1/confirmations/{pending.id}"

    plain = await call(monkeypatch, service, "POST", url, json_body={"approved": True}, **REMOTE)
    assert plain.status_code == 401  # a bare tap is not enough once a passkey exists
    executor.execute_multiple.assert_not_awaited()

    challenge = await call(monkeypatch, service, "POST", url + "/challenge", **REMOTE)
    credential = phone.assert_(challenge.json()["options"])
    approved = await call(monkeypatch, service, "POST", url, json_body={"approved": True, "credential": credential}, **REMOTE)

    assert approved.status_code == 200
    executor.execute_multiple.assert_awaited_once_with([SHUTDOWN])
    cookie = approved.headers["set-cookie"]
    assert "aiden_grant=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" in cookie

    token = cookie.split("aiden_grant=")[1].split(";")[0]
    status = await call(monkeypatch, service, "GET", "/api/v1/passkeys/status", headers={**REMOTE["headers"], "Cookie": f"aiden_grant={token}"}, client=REMOTE["client"])
    assert 0 < status.json()["grant_seconds_left"] <= 600


@pytest.mark.asyncio
async def test_pc_can_still_approve_with_a_plain_tap(tmp_path, monkeypatch):
    import src.execution.command_executor as executor_module
    import src.execution.remote_confirmation as confirmations
    import src.core.assistant as assistant_module

    service = make_service(tmp_path)
    enrol(service)
    store = RemoteConfirmations()
    monkeypatch.setattr(confirmations, "_store", store)
    executor = SimpleNamespace(execute_multiple=AsyncMock(return_value=[{"success": True}]))
    monkeypatch.setattr(executor_module, "get_command_executor", lambda: executor)

    async def get_assistant():
        return SimpleNamespace(_broadcast_assistant_message=AsyncMock())

    monkeypatch.setattr(assistant_module, "get_assistant", get_assistant)
    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", AsyncMock())
    pending = store.add([(SHUTDOWN, "shutdown the PC")])

    response = await call(monkeypatch, service, "POST", f"/api/v1/confirmations/{pending.id}", json_body={"approved": True})

    assert response.status_code == 200
    executor.execute_multiple.assert_awaited_once()


@pytest.mark.asyncio
async def test_activity_feed_is_for_the_pc_only(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    monkeypatch.setattr("src.utils.audit.recent", lambda limit=30: [{"time": "2026-12-02T10:00:00", "event": "blocked"}])
    remote = await call(monkeypatch, service, "GET", "/api/v1/passkeys/activity", **REMOTE)
    local = await call(monkeypatch, service, "GET", "/api/v1/passkeys/activity")
    assert remote.status_code == 403
    assert local.status_code == 200 and local.json()["events"][0]["event"] == "blocked"
    assert local.json()["active_approvals"] == 0


def test_recent_reads_newest_first_and_skips_damage(tmp_path, monkeypatch):
    import src.utils.audit as audit_module

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "remote_audit.jsonl").write_text('not json\n{"event":"a"}\n{"event":"b"}\n', encoding="utf-8")
    monkeypatch.setattr("src.utils.paths.app_root", lambda: tmp_path)
    assert [item["event"] for item in audit_module.recent(5)] == ["b", "a"]


def test_clear_empties_the_audit_trail(tmp_path, monkeypatch):
    import src.utils.audit as audit_module

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "remote_audit.jsonl").write_text('{"event":"a"}\n', encoding="utf-8")
    (logs / "remote_audit.jsonl.1").write_text('{"event":"old"}\n', encoding="utf-8")
    monkeypatch.setattr("src.utils.paths.app_root", lambda: tmp_path)
    assert audit_module.clear() == 2
    assert audit_module.recent(5) == []
    assert not (logs / "remote_audit.jsonl.1").exists()


@pytest.mark.asyncio
async def test_only_the_pc_can_clear_the_activity_list(tmp_path, monkeypatch):
    cleared = []
    monkeypatch.setattr("src.utils.audit.clear", lambda: cleared.append(1) or 1)
    service = make_service(tmp_path)
    remote = await call(monkeypatch, service, "DELETE", "/api/v1/passkeys/activity", **REMOTE)
    local = await call(monkeypatch, service, "DELETE", "/api/v1/passkeys/activity")
    assert remote.status_code == 403 and local.status_code == 200 and cleared == [1]
