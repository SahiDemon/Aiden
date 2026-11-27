"""Voice and model catalogs for the Settings -> Speech panel.

Gemini voice list precedence (first non-empty wins):

1. ``config/tts_voices.json`` -> ``gemini.voices`` (human-edited, hot-reloaded on mtime change)
2. the Gemini voice library (``GET /v1beta/voices``), cached in memory for one hour
3. ``BUILTIN_GEMINI_VOICES`` (works fully offline)

Edge voices come from ``edge_tts.list_voices()`` (English only, cached for one hour) with a
static fallback. Nothing here logs or returns API keys.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.utils.logger import get_logger

logger = get_logger(__name__)

VOICES_FILE = Path(__file__).resolve().parents[2] / "config" / "tts_voices.json"
GEMINI_VOICES_URL = "https://generativelanguage.googleapis.com/v1beta/voices"
CACHE_TTL_SECONDS = 3600
FAILURE_TTL_SECONDS = 60  # after a failed network lookup, do not retry for this long
DEFAULT_LANGUAGE_CODES = ("en-US",)
_MAX_VOICE_PAGES = 5

BUILTIN_GEMINI_MODELS: List[Dict[str, str]] = [
    {"id": "gemini-3.8-flash-lite-tts", "label": "Flash Lite TTS", "note": "Fast, cheaper"},
    {"id": "gemini-3.8-flash-tts", "label": "Flash TTS", "note": "Richer, slower"},
    {"id": "gemini-3.1-flash-tts-preview", "label": "3.1 Flash TTS (preview)", "note": "Previous generation"},
]

_BUILTIN_NAMES = (
    "Fola", "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia",
    "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi", "Vindemiatrix",
    "Sadachbia", "Sadaltager", "Sulafat",
)
BUILTIN_GEMINI_VOICES: List[Dict[str, str]] = [
    {"id": name, "name": name, "gender": "", "accent": "", "note": ""} for name in _BUILTIN_NAMES
]

# Fallback when edge_tts cannot reach Microsoft (offline). id is the Edge ShortName.
_STATIC_EDGE = (
    ("en-US-AvaNeural", "Ava", "en-US", "Female"), ("en-US-AndrewNeural", "Andrew", "en-US", "Male"),
    ("en-US-EmmaNeural", "Emma", "en-US", "Female"), ("en-US-BrianNeural", "Brian", "en-US", "Male"),
    ("en-US-JennyNeural", "Jenny", "en-US", "Female"), ("en-US-GuyNeural", "Guy", "en-US", "Male"),
    ("en-US-AriaNeural", "Aria", "en-US", "Female"), ("en-US-DavisNeural", "Davis", "en-US", "Male"),
    ("en-US-MichelleNeural", "Michelle", "en-US", "Female"), ("en-US-RogerNeural", "Roger", "en-US", "Male"),
    ("en-GB-SoniaNeural", "Sonia", "en-GB", "Female"), ("en-GB-RyanNeural", "Ryan", "en-GB", "Male"),
    ("en-GB-LibbyNeural", "Libby", "en-GB", "Female"), ("en-GB-ThomasNeural", "Thomas", "en-GB", "Male"),
    ("en-AU-NatashaNeural", "Natasha", "en-AU", "Female"), ("en-AU-WilliamNeural", "William", "en-AU", "Male"),
    ("en-CA-ClaraNeural", "Clara", "en-CA", "Female"), ("en-CA-LiamNeural", "Liam", "en-CA", "Male"),
    ("en-IE-EmilyNeural", "Emily", "en-IE", "Female"), ("en-IE-ConnorNeural", "Connor", "en-IE", "Male"),
    ("en-IN-NeerjaNeural", "Neerja", "en-IN", "Female"), ("en-IN-PrabhatNeural", "Prabhat", "en-IN", "Male"),
)
STATIC_EDGE_VOICES: List[Dict[str, str]] = [
    {"id": i, "name": n, "locale": loc, "gender": g} for i, n, loc, g in _STATIC_EDGE
]


# --------------------------------------------------------------------------
# Edge rate
# --------------------------------------------------------------------------

def edge_rate_string(rate: Any) -> str:
    """Map a speed multiplier (1.0 = normal) to Edge's ``+N%`` rate string.

    Linear: 1.15 -> ``+15%`` (what the old 0.8-1.2 bucket produced), 1.0 -> ``+0%``. Every step is distinct.
    """
    try:
        value = float(rate)
    except (TypeError, ValueError):
        value = 1.0
    percent = max(-50, min(50, round((value - 1.0) * 100)))
    return f"{percent:+d}%"


# --------------------------------------------------------------------------
# Gemini voices
# --------------------------------------------------------------------------

def _clean(value: Any, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def normalize_voice(entry: Any) -> Optional[Dict[str, str]]:
    """Accept ``"Fola"`` or ``{"id"/"name"/"display_name", gender, accent, note|description}``."""
    if isinstance(entry, str):
        entry = {"id": entry}
    if not isinstance(entry, dict):
        return None
    voice_id = _clean(entry.get("id") or entry.get("display_name") or entry.get("name"), 64)
    if not voice_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _\-]*", voice_id):
        return None
    return {
        "id": voice_id,
        "name": _clean(entry.get("name") or entry.get("display_name") or voice_id, 64),
        "gender": _clean(entry.get("gender"), 16).lower(),
        "accent": _clean(entry.get("accent"), 48),
        "note": _clean(entry.get("note") or entry.get("description"), 160),
    }


def _dedupe(voices: Sequence[Any]) -> List[Dict[str, str]]:
    seen: set = set()
    result: List[Dict[str, str]] = []
    for entry in voices or []:
        voice = normalize_voice(entry)
        if voice and voice["id"].lower() not in seen:
            seen.add(voice["id"].lower())
            result.append(voice)
    return result


class VoiceCatalog:
    """Holds the hot-reloaded file, the 1 hour API cache and the Edge cache."""

    def __init__(self, path: Path = VOICES_FILE, ttl: float = CACHE_TTL_SECONDS, clock=time.monotonic):
        self.path = Path(path)
        self.ttl = ttl
        self._clock = clock
        self._file_sig: Optional[Tuple[int, int]] = None
        self._file_data: Dict[str, Any] = {}
        self._api_cache: Dict[Tuple[str, ...], Tuple[float, List[Dict[str, str]]]] = {}
        self._edge_cache: Optional[Tuple[float, List[Dict[str, str]]]] = None
        self._api_failed_until: Dict[Tuple[str, ...], float] = {}
        self._edge_failed_until = 0.0

    # -- file ---------------------------------------------------------------
    def file_config(self) -> Dict[str, Any]:
        """Parsed ``tts_voices.json`` (``{}`` if missing/invalid); re-read when mtime/size changes."""
        try:
            stat = self.path.stat()
        except OSError:
            self._file_sig, self._file_data = None, {}
            return self._file_data
        signature = (stat.st_mtime_ns, stat.st_size)
        if signature != self._file_sig:
            self._file_sig = signature
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
                self._file_data = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError) as exc:
                logger.warning("tts_voices.json is not valid JSON (%s); ignoring it", exc)
                self._file_data = {}
        return self._file_data

    def _gemini_file(self) -> Dict[str, Any]:
        section = self.file_config().get("gemini")
        return section if isinstance(section, dict) else {}

    def gemini_models(self) -> List[Dict[str, str]]:
        models: List[Dict[str, str]] = []
        for item in self._gemini_file().get("models") or []:
            if isinstance(item, str):
                item = {"id": item}
            if isinstance(item, dict) and _clean(item.get("id"), 80):
                model_id = _clean(item["id"], 80)
                if re.fullmatch(r"[A-Za-z0-9._\-]+", model_id):
                    models.append({"id": model_id, "label": _clean(item.get("label") or model_id, 60),
                                   "note": _clean(item.get("note"), 80)})
        return models or [dict(m) for m in BUILTIN_GEMINI_MODELS]

    def language_codes(self) -> Tuple[str, ...]:
        codes = self._gemini_file().get("language_codes")
        if isinstance(codes, list):
            cleaned = tuple(c for c in (_clean(c, 12) for c in codes) if re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", c))
            if cleaned:
                return cleaned
        return DEFAULT_LANGUAGE_CODES

    # -- Gemini API ---------------------------------------------------------
    async def fetch_api_voices(self, api_key: str, language_codes: Sequence[str], http_client=None) -> List[Dict[str, str]]:
        """English prebuilt voices from the voice library. Raises on any failure."""
        import httpx

        owns = http_client is None
        client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0))
        voices: List[Dict[str, str]] = []
        try:
            for code in language_codes:
                token = ""
                for _ in range(_MAX_VOICE_PAGES):
                    params = {"type": "prebuilt", "language_code": code, "page_size": "1000"}
                    if token:
                        params["page_token"] = token
                    response = await client.get(GEMINI_VOICES_URL, params=params,
                                                headers={"x-goog-api-key": api_key})
                    if response.status_code != 200:
                        raise RuntimeError(f"voice library HTTP {response.status_code}")
                    payload = response.json()
                    for item in payload.get("voices") or []:
                        voices.append({**item, "id": item.get("display_name") or item.get("id")})
                    token = payload.get("next_page_token") or payload.get("nextPageToken") or ""
                    if not token:
                        break
        finally:
            if owns:
                await client.aclose()
        return _dedupe(voices)

    async def gemini_voices(self, api_keys: Sequence[str] = (), http_client=None,
                            allow_fetch: bool = True) -> Tuple[List[Dict[str, str]], str]:
        """Return ``(voices, source)`` where source is ``file``, ``api`` or ``builtin``.

        ``allow_fetch=False`` never touches the network (file, fresh cache, else built-in).
        """
        from_file = _dedupe(self._gemini_file().get("voices") or [])
        if from_file:
            return from_file, "file"

        codes = self.language_codes()
        cached = self._api_cache.get(codes)
        if cached and self._clock() - cached[0] < self.ttl:
            return [dict(v) for v in cached[1]], "api"
        if api_keys and allow_fetch and self._clock() >= self._api_failed_until.get(codes, 0.0):
            try:
                fetched = await self.fetch_api_voices(api_keys[0], codes, http_client)
            except Exception as exc:  # network, quota, bad key, malformed payload
                logger.warning("Gemini voice library unavailable (%s); using the built-in list", type(exc).__name__)
                fetched = []
            if fetched:
                self._api_cache[codes] = (self._clock(), fetched)
                return [dict(v) for v in fetched], "api"
            self._api_failed_until[codes] = self._clock() + FAILURE_TTL_SECONDS
        return [dict(v) for v in BUILTIN_GEMINI_VOICES], "builtin"

    # -- Edge ----------------------------------------------------------------
    async def edge_voices(self, lister=None) -> List[Dict[str, str]]:
        if self._edge_cache and self._clock() - self._edge_cache[0] < self.ttl:
            return [dict(v) for v in self._edge_cache[1]]
        if self._clock() < self._edge_failed_until:
            return [dict(v) for v in STATIC_EDGE_VOICES]
        voices: List[Dict[str, str]] = []
        try:
            if lister is None:
                import asyncio
                import edge_tts

                raw = await asyncio.wait_for(edge_tts.list_voices(), timeout=8)
            else:
                raw = await lister()
            for item in raw or []:
                locale = str(item.get("Locale") or "")
                short = str(item.get("ShortName") or "")
                if not locale.lower().startswith("en-") or not short:
                    continue
                label = short.split("-", 2)[-1].replace("Neural", "")
                label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label).strip() or short
                voices.append({"id": short, "name": label, "locale": locale, "gender": str(item.get("Gender") or "")})
        except Exception as exc:
            logger.warning("Edge voice list unavailable (%s); using the built-in list", type(exc).__name__)
            voices = []
        if not voices:
            self._edge_failed_until = self._clock() + FAILURE_TTL_SECONDS
            return [dict(v) for v in STATIC_EDGE_VOICES]
        voices.sort(key=lambda v: (v["locale"], v["name"]))
        self._edge_cache = (self._clock(), voices)
        return [dict(v) for v in voices]


_catalog: Optional[VoiceCatalog] = None


def get_catalog() -> VoiceCatalog:
    global _catalog
    if _catalog is None:
        _catalog = VoiceCatalog()
    return _catalog
