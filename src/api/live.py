"""REST + WebSocket endpoints for Live (realtime voice) mode.

The WebSocket sits behind ``AccessControlMiddleware`` like every other route, so
remote (Cloudflare Tunnel) use needs a valid Access JWT or API token.

Protocol (browser <-> /api/v1/live/ws):
  client -> server  binary: PCM16 mono 16 kHz microphone audio
                    json: {type: start, model?, voice?} | {type: stop} | {type: audio_end}
                          | {type: text, text} | {type: confirm, id, approved}
  server -> client  binary: PCM16 mono 24 kHz Aiden voice
                    json: state, ready, transcript, interrupted, turn_complete, tool,
                          confirm_request, confirm_result, usage, warning, error, ended
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.live.budget import DailyBudget
from src.live.session import KNOWN_MODELS, LiveSession, default_connect_factory
from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1/live", tags=["live"])

VOICES = [
    {"name": "Fola", "note": "Natural, conversational"},
    {"name": "Sulafat", "note": "Warm"},
    {"name": "Achird", "note": "Friendly"},
    {"name": "Aoede", "note": "Breezy"},
    {"name": "Puck", "note": "Upbeat"},
    {"name": "Kore", "note": "Firm"},
    {"name": "Charon", "note": "Informative"},
    {"name": "Zephyr", "note": "Bright"},
]

_active: Optional[LiveSession] = None
_lock = asyncio.Lock()


def _api_key() -> str:
    g = get_settings().gemini
    for key in (g.api_key, g.api_key_1, g.api_key_2, g.api_key_3):
        if key:
            return key
    return ""


def make_connect_factory():  # patched in tests
    key = _api_key()
    if not key:
        raise RuntimeError("No Gemini API key configured")
    return default_connect_factory(key)


def _budget() -> DailyBudget:
    return DailyBudget(get_settings().live.daily_budget_usd)


def origin_allowed(origin: Optional[str], headers: Any = None, server_port: Optional[int] = None) -> bool:
    """Browsers always send Origin on WebSocket handshakes; non-browser clients may omit it.

    Fixed allow-list only: loopback on the real listening port, API_CORS_ORIGINS and
    LIVE_ALLOWED_ORIGINS (e.g. this machine's own MagicDNS name). The Host header is
    attacker-controlled (DNS rebinding) and any *.ts.net host can be an attacker's Funnel
    page, so neither is ever trusted.
    """
    if not origin:
        return True
    api = get_settings().api
    allowed = {
        "http://localhost:3000",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    }
    for port in {api.port, server_port} - {None}:  # server_port is the real listening socket, not a header
        allowed.update({f"http://localhost:{port}", f"http://127.0.0.1:{port}", f"http://[::1]:{port}",
                        f"https://localhost:{port}"})
    for raw in (api.cors_origins, get_settings().live.allowed_origins):
        allowed.update(item.strip().rstrip("/") for item in raw.split(",") if item.strip())
    return origin.rstrip("/") in allowed


def public_status() -> Dict[str, Any]:
    live = get_settings().live
    budget = _budget()
    return {
        "enabled": live.enabled,
        "configured": bool(_api_key()),
        "active": _active is not None,
        "model": live.model,
        "models": [{"id": m, "label": {"gemini-3.8-live": "3.8 Live", "gemini-3.8-live-extended-thinking": "3.8 Extended thinking",
                                       "gemini-3.1-flash-live-preview": "3.1 Flash Live (legacy)"}[m]} for m in KNOWN_MODELS],
        "voice": live.voice,
        "voices": VOICES,
        "limits": {"max_session_minutes": live.max_session_minutes, "idle_timeout_seconds": live.idle_timeout_seconds},
        "pricing": {"audio_in_per_m": live.price_audio_in_per_m, "audio_out_per_m": live.price_audio_out_per_m,
                    "approx_usd_per_minute": 0.06},
        "budget": {"day_limit_usd": budget.limit_usd, "day_spent_usd": round(budget.spent(), 4)},
    }


@router.get("/status")
async def live_status() -> Dict[str, Any]:
    return public_status()


@router.websocket("/ws")
async def live_ws(websocket: WebSocket) -> None:
    global _active
    live = get_settings().live
    if not origin_allowed(websocket.headers.get("origin"), websocket.headers, (websocket.scope.get("server") or (None, None))[1]):
        await websocket.close(code=1008)
        return
    await websocket.accept()

    async def send_json(payload: Dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(payload))

    async def send_bytes(data: bytes) -> None:
        await websocket.send_bytes(data)

    if not live.enabled:
        await send_json({"type": "error", "code": "disabled", "message": "Live mode is turned off (LIVE_ENABLED=false)."})
        await websocket.close()
        return

    session: Optional[LiveSession] = None
    owner = False
    try:
        while True:
            incoming = await websocket.receive()
            if incoming.get("type") == "websocket.disconnect":
                break
            data = incoming.get("bytes")
            if data is not None:
                if session:
                    await session.feed_audio(data)
                continue
            try:
                msg = json.loads(incoming.get("text") or "{}")
            except json.JSONDecodeError:
                continue
            kind = msg.get("type")
            if session is not None and session.state == "ended" and kind == "start":
                session, owner = None, False  # previous session finished; allow a fresh start

            if kind == "start" and session is None:
                if _budget().remaining() <= 0:
                    await send_json({"type": "error", "code": "budget", "message": "Today's Live budget is used up."})
                    continue
                async with _lock:
                    if _active is not None:
                        await send_json({"type": "error", "code": "busy", "message": "Live is already running in another tab."})
                        continue
                    try:
                        connect = make_connect_factory()
                    except Exception as exc:
                        await send_json({"type": "error", "code": "config", "message": str(exc)})
                        continue
                    model = msg.get("model") if msg.get("model") in KNOWN_MODELS else None
                    voice = msg.get("voice") if isinstance(msg.get("voice"), str) and len(msg["voice"]) < 40 else None
                    session = LiveSession(live, send_json, send_bytes, connect, budget=_budget())
                    _active = session
                    owner = True
                    await session.start(model, voice)
                    asyncio.create_task(_release_when_done(session))
            elif kind == "stop":
                if session:
                    await session.stop("user")
                    break
            elif session and kind == "audio_end":
                await session.audio_end()
            elif session and kind == "text" and isinstance(msg.get("text"), str):
                await session.send_text(msg["text"][:2000])
            elif session and kind == "confirm" and isinstance(msg.get("id"), str):
                await session.confirm(msg["id"], bool(msg.get("approved")))
            elif kind == "ping":
                await send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.error("Live websocket error: %s", exc, exc_info=True)
    finally:
        if session and owner:
            # Never leave a billing session behind a closed tab.
            await session.stop("disconnected")
        try:
            await websocket.close()
        except Exception:
            pass


async def _release_when_done(session: LiveSession) -> None:
    global _active
    try:
        await session.wait()
    except BaseException:
        pass
    finally:
        if _active is session:
            _active = None


async def shutdown_live() -> None:
    if _active is not None:
        await _active.stop("shutdown")
