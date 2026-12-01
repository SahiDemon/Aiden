"""Access control for the Aiden API.

Requests reach the API from three places:

* Direct loopback (tray, overlay, local dashboard) - trusted.
* Tailscale (``tailscale serve`` proxies from loopback and adds
  ``Tailscale-User-Login``; the tailnet is already private) - trusted.
* Cloudflare Tunnel (cloudflared also connects from loopback, but Cloudflare
  adds ``Cf-Connecting-Ip`` / ``Cf-Ray``) - public internet, so it must prove
  itself with a valid Cloudflare Access JWT or the shared ``API_AUTH_TOKEN``.

Anything not on loopback or the Tailscale range must also authenticate.
Unconfigured tunnel traffic is rejected (fail closed).
"""
from __future__ import annotations

import hmac
import ipaddress
import time
from typing import Any, Dict, Iterable, Optional, Tuple
from urllib.parse import parse_qs
from urllib.request import urlopen

from src.utils.logger import get_logger

logger = get_logger(__name__)

_TUNNEL_HEADERS = (b"cf-connecting-ip", b"cf-ray", b"cf-access-jwt-assertion", b"x-forwarded-for")
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_TAILSCALE_NET6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
_JWKS_TTL_SECONDS = 3600
# Tolerated drift between this PC's clock and Cloudflare's when checking JWT times.
_CLOCK_SKEW_SECONDS = 120


def _is_trusted_ip(value: Optional[str]) -> bool:
    if not value:
        return False
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.is_loopback or ip in _TAILSCALE_NET or ip in _TAILSCALE_NET6


class AccessPolicy:
    """Decides whether an ASGI request may proceed."""

    def __init__(
        self,
        auth_token: str = "",
        cf_team_domain: str = "",
        cf_aud: str = "",
    ) -> None:
        self.auth_token = auth_token.strip()
        domain = cf_team_domain.strip().removeprefix("https://").rstrip("/")
        self.cf_team_domain = domain
        self.cf_aud = cf_aud.strip()
        self._jwks_client: Any = None
        self._jwks_loaded_at = 0.0

    @property
    def cf_access_configured(self) -> bool:
        return bool(self.cf_team_domain and self.cf_aud)

    # ---- helpers -------------------------------------------------------
    @staticmethod
    def _headers(scope: Dict[str, Any]) -> Dict[bytes, bytes]:
        return {k.lower(): v for k, v in scope.get("headers", [])}

    def _extract_token(self, scope: Dict[str, Any], headers: Dict[bytes, bytes]) -> str:
        auth = headers.get(b"authorization", b"").decode("latin-1")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        alt = headers.get(b"x-aiden-token", b"").decode("latin-1").strip()
        if alt:
            return alt
        # Browsers cannot set headers on WebSocket handshakes.
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        return (query.get("token") or [""])[0]

    def _token_valid(self, supplied: str) -> bool:
        return bool(self.auth_token and supplied) and hmac.compare_digest(
            supplied.encode(), self.auth_token.encode()
        )

    def _cf_jwt_valid(self, jwt_value: str) -> bool:
        if not (self.cf_access_configured and jwt_value):
            return False
        try:
            import jwt  # PyJWT

            now = time.time()
            if self._jwks_client is None or now - self._jwks_loaded_at > _JWKS_TTL_SECONDS:
                self._jwks_client = jwt.PyJWKClient(
                    f"https://{self.cf_team_domain}/cdn-cgi/access/certs"
                )
                self._jwks_loaded_at = now
            signing_key = self._jwks_client.get_signing_key_from_jwt(jwt_value)
            jwt.decode(
                jwt_value,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.cf_aud,
                issuer=f"https://{self.cf_team_domain}",
                leeway=_CLOCK_SKEW_SECONDS,
            )
            return True
        except Exception as exc:  # invalid signature, expired, JWKS fetch failure...
            logger.warning("Cloudflare Access JWT rejected: %s", exc)
            return False

    # ---- decision ------------------------------------------------------
    def check(self, scope: Dict[str, Any]) -> Tuple[bool, str]:
        """Return (allowed, reason)."""
        headers = self._headers(scope)
        client = scope.get("client")
        client_ip = client[0] if client else None

        via_tunnel = any(h in headers for h in _TUNNEL_HEADERS[:3])
        via_tailscale = b"tailscale-user-login" in headers and _is_trusted_ip(client_ip)

        if not via_tunnel and _is_trusted_ip(client_ip):
            return True, "tailscale" if via_tailscale else "local"

        # Public path: tunnel traffic or a non-local peer.
        jwt_value = headers.get(b"cf-access-jwt-assertion", b"").decode("latin-1")
        if self._cf_jwt_valid(jwt_value):
            return True, "cloudflare-access"
        if self._token_valid(self._extract_token(scope, headers)):
            return True, "token"
        if not (self.cf_access_configured or self.auth_token):
            return False, "remote access is not configured (set API_AUTH_TOKEN or Cloudflare Access)"
        return False, "authentication required"


class AccessControlMiddleware:
    """Pure ASGI middleware so it covers HTTP and WebSocket handshakes."""

    # Health probe stays open for local monitoring; it never reveals secrets.
    OPEN_PATHS = frozenset({"/api/v1/health"})

    def __init__(self, app: Any, policy: AccessPolicy) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope["type"]
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        # CORS preflights carry no credentials; CORSMiddleware sits outside us.
        if scope_type == "http" and scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        allowed, reason = self.policy.check(scope)
        if allowed or (scope_type == "http" and scope.get("path") in self.OPEN_PATHS):
            # Record how the caller got in ("local" is direct loopback only) so handlers
            # can treat remote callers more carefully, e.g. confirm dangerous commands.
            scope.setdefault("state", {})["access_origin"] = reason if allowed else "unauthenticated"
            await self.app(scope, receive, send)
            return

        logger.warning(
            "Blocked %s %s from %s: %s",
            scope_type,
            scope.get("path"),
            (scope.get("client") or ("?",))[0],
            reason,
        )
        if scope_type == "websocket":
            # Consume the connect event, then refuse the handshake (HTTP 403).
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return

        body = b'{"detail":"Forbidden"}'
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def parse_origins(raw: str) -> Iterable[str]:
    return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
