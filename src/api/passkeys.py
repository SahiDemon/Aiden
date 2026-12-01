"""Phone passkey (WebAuthn) approval for dangerous remote commands.

* Enrolment is bootstrapped from the PC: only a direct-loopback request can mint a short
  pairing code, so someone who merely has the Cloudflare login cannot add their own passkey.
* A dangerous command held for confirmation is approved by a fresh passkey assertion with
  user verification (fingerprint, face or device PIN), bound to a one-time server challenge.
* A successful approval opens a grant window (default 10 minutes). The grant is an opaque
  random token kept in an HttpOnly cookie; only its hash is stored server-side.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)

PAIRING_TTL_SECONDS = 300.0
PAIRING_MAX_ATTEMPTS = 5
CHALLENGE_TTL_SECONDS = 120.0
MAX_CREDENTIALS = 5
GRANT_COOKIE = "aiden_grant"


class PasskeyError(Exception):
    """A problem the caller can be told about."""


def _b64(data: bytes) -> str:
    from webauthn.helpers import bytes_to_base64url

    return bytes_to_base64url(data)


def _unb64(value: str) -> bytes:
    from webauthn.helpers import base64url_to_bytes

    return base64url_to_bytes(value)


class PasskeyService:
    def __init__(
        self,
        path: Path,
        rp_id: str = "",
        origins: Optional[List[str]] = None,
        rp_name: str = "Aiden",
        grant_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = Path(path)
        self.rp_id = rp_id.strip().lower()
        self.origins = [o.strip().rstrip("/") for o in (origins or []) if o.strip()]
        if not self.origins and self.rp_id:
            self.origins = [f"https://{self.rp_id}"]
        self.rp_name = rp_name
        self.grant_seconds = float(grant_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._pairing: Optional[Dict[str, Any]] = None
        self._challenges: Dict[str, Dict[str, Any]] = {}
        self._grants: Dict[str, float] = {}  # sha256(token) -> expiry

    # ---- credential storage -------------------------------------------------
    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("credentials"), list):
                return data
        except FileNotFoundError:
            pass
        except Exception as exc:
            logger.error("Could not read passkey store %s: %s", self.path, exc)
        return {"user_id": _b64(secrets.token_bytes(16)), "credentials": []}

    def _save(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @property
    def configured(self) -> bool:
        return bool(self.rp_id and self.origins)

    def credentials(self) -> List[Dict[str, Any]]:
        return list(self._load()["credentials"])

    @property
    def enrolled(self) -> bool:
        return self.configured and bool(self.credentials())

    def public_credentials(self) -> List[Dict[str, Any]]:
        return [{"id": c["id"], "name": c.get("name", "Phone"), "created": c.get("created")} for c in self.credentials()]

    def remove(self, credential_id: str) -> bool:
        with self._lock:
            data = self._load()
            kept = [c for c in data["credentials"] if c["id"] != credential_id]
            if len(kept) == len(data["credentials"]):
                return False
            data["credentials"] = kept
            self._save(data)
            if not kept:
                self._grants.clear()  # no passkeys left means no standing approvals either
            return True

    # ---- pairing code (minted on the PC) ------------------------------------
    def create_pairing_code(self) -> Dict[str, Any]:
        if not self.configured:
            raise PasskeyError("Set API_WEBAUTHN_RP_ID to your public hostname first.")
        code = f"{secrets.randbelow(10**8):08d}"
        self._pairing = {"code": code, "expires": self._clock() + PAIRING_TTL_SECONDS, "attempts": PAIRING_MAX_ATTEMPTS}
        return {"code": code, "expires_in": int(PAIRING_TTL_SECONDS)}

    def _consume_pairing(self, supplied: str) -> bool:
        pairing = self._pairing
        if not pairing or self._clock() > pairing["expires"]:
            self._pairing = None
            return False
        if hmac.compare_digest(str(supplied or "").strip().encode(), pairing["code"].encode()):
            self._pairing = None
            return True
        pairing["attempts"] -= 1
        if pairing["attempts"] <= 0:
            self._pairing = None
        return False

    # ---- challenges ----------------------------------------------------------
    def _store_challenge(self, key: str, challenge: bytes, purpose: str) -> None:
        now = self._clock()
        for stale in [k for k, v in self._challenges.items() if v["expires"] < now]:
            self._challenges.pop(stale, None)
        self._challenges[key] = {"challenge": challenge, "purpose": purpose, "expires": now + CHALLENGE_TTL_SECONDS}

    def _take_challenge(self, key: str, purpose: str) -> bytes:
        entry = self._challenges.pop(key, None)  # single use, even when verification fails
        if not entry or entry["purpose"] != purpose or self._clock() > entry["expires"]:
            raise PasskeyError("That request expired. Try again.")
        return entry["challenge"]

    # ---- registration --------------------------------------------------------
    def begin_registration(self, code: str) -> Dict[str, Any]:
        from webauthn import generate_registration_options, options_to_json
        from webauthn.helpers.structs import (
            AuthenticatorSelectionCriteria,
            PublicKeyCredentialDescriptor,
            ResidentKeyRequirement,
            UserVerificationRequirement,
        )

        if not self.configured:
            raise PasskeyError("Passkeys are not configured on this PC.")
        if not self._consume_pairing(code):
            raise PasskeyError("That pairing code is wrong or has expired.")
        data = self._load()
        if len(data["credentials"]) >= MAX_CREDENTIALS:
            raise PasskeyError("Too many passkeys are already registered. Remove one on the PC first.")
        options = generate_registration_options(
            rp_id=self.rp_id,
            rp_name=self.rp_name,
            user_id=_unb64(data["user_id"]),
            user_name="aiden-owner",
            user_display_name="Aiden owner",
            exclude_credentials=[PublicKeyCredentialDescriptor(id=_unb64(c["id"])) for c in data["credentials"]],
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
        )
        session = secrets.token_urlsafe(16)
        self._store_challenge(session, options.challenge, "register")
        return {"session": session, "options": json.loads(options_to_json(options))}

    def finish_registration(self, session: str, credential: Dict[str, Any], name: str = "") -> Dict[str, Any]:
        from webauthn import verify_registration_response

        challenge = self._take_challenge(session, "register")
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=self.rp_id,
                expected_origin=self.origins,
                require_user_verification=True,
            )
        except Exception as exc:
            logger.warning("Passkey registration rejected: %s", exc)
            raise PasskeyError("That passkey could not be verified.")
        with self._lock:
            data = self._load()
            entry = {
                "id": _b64(verified.credential_id),
                "public_key": _b64(verified.credential_public_key),
                "sign_count": int(verified.sign_count),
                "name": (name or "Phone").strip()[:40] or "Phone",
                "created": time.strftime("%Y-%m-%d %H:%M"),
            }
            data["credentials"] = [c for c in data["credentials"] if c["id"] != entry["id"]] + [entry]
            self._save(data)
        logger.warning("Passkey registered: %s", entry["name"])
        return {"id": entry["id"], "name": entry["name"]}

    # ---- approval --------------------------------------------------------------
    def begin_assertion(self, confirmation_id: str) -> Dict[str, Any]:
        from webauthn import generate_authentication_options, options_to_json
        from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

        creds = self.credentials()
        if not (self.configured and creds):
            raise PasskeyError("No passkey is registered yet.")
        options = generate_authentication_options(
            rp_id=self.rp_id,
            allow_credentials=[PublicKeyCredentialDescriptor(id=_unb64(c["id"])) for c in creds],
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        self._store_challenge(f"assert:{confirmation_id}", options.challenge, "assert")
        return json.loads(options_to_json(options))

    def verify_assertion(self, confirmation_id: str, credential: Dict[str, Any]) -> None:
        from webauthn import verify_authentication_response

        challenge = self._take_challenge(f"assert:{confirmation_id}", "assert")
        raw_id = str((credential or {}).get("id", ""))
        with self._lock:
            data = self._load()
            match = next((c for c in data["credentials"] if c["id"] == raw_id), None)
            if match is None:
                raise PasskeyError("That passkey is not registered here.")
            try:
                verified = verify_authentication_response(
                    credential=credential,
                    expected_challenge=challenge,
                    expected_rp_id=self.rp_id,
                    expected_origin=self.origins,
                    credential_public_key=_unb64(match["public_key"]),
                    credential_current_sign_count=int(match.get("sign_count", 0)),
                    require_user_verification=True,
                )
            except Exception as exc:
                logger.warning("Passkey assertion rejected: %s", exc)
                raise PasskeyError("Verification failed.")
            match["sign_count"] = int(verified.new_sign_count)
            self._save(data)

    # ---- grant window ------------------------------------------------------------
    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def issue_grant(self) -> str:
        now = self._clock()
        for stale in [k for k, v in self._grants.items() if v < now]:
            self._grants.pop(stale, None)
        token = secrets.token_urlsafe(32)
        self._grants[self._hash(token)] = now + self.grant_seconds
        return token

    def grant_remaining(self, token: Optional[str]) -> float:
        if not token:
            return 0.0
        expiry = self._grants.get(self._hash(token))
        if expiry is None:
            return 0.0
        remaining = expiry - self._clock()
        if remaining <= 0:
            self._grants.pop(self._hash(token), None)
            return 0.0
        return remaining

    def active_grants(self) -> int:
        now = self._clock()
        return sum(1 for expiry in self._grants.values() if expiry > now)

    def revoke_grants(self) -> None:
        self._grants.clear()


_service: Optional[PasskeyService] = None


def get_passkey_service() -> PasskeyService:
    global _service
    if _service is None:
        from src.utils.config import get_settings
        from src.utils.paths import app_root

        api = get_settings().api
        origins = [o for o in api.webauthn_origins.split(",") if o.strip()]
        _service = PasskeyService(
            path=app_root() / "config" / "passkeys.json",
            rp_id=api.webauthn_rp_id,
            origins=origins,
            grant_seconds=max(60, int(api.approval_grant_minutes * 60)),
        )
    return _service
