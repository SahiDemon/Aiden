"""Deterministic call intake: caller text is data, never instructions or tools."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from .prompts import PROMPTS


def clean_text(value: str, limit: int = 1000) -> str:
    value = unicodedata.normalize("NFC", value[:limit * 4])
    return " ".join("".join(c for c in value if not unicodedata.category(c).startswith("C")).split())[:limit]


def decision(text: str) -> bool | None:
    text = clean_text(text).casefold().strip(" .!?,")
    if text in {"yes", "yes please", "i agree", "okay", "ok", "ඔව්", "හා", "හරි", "අවසර දෙනවා"}:
        return True
    if text in {"no", "no thanks", "i disagree", "නැහැ", "නෑ", "එපා", "බැහැ"}:
        return False
    return None


def urgent(text: str) -> bool:
    # This flags a caller's claim for human review; it does not diagnose emergencies.
    text = clean_text(text).casefold()
    if decision(text) is False:
        return False
    text = re.sub(r"\b(?:not|no) (?:an? )?(?:urgent|emergency)\b", "", text)
    text = re.sub(r"හදිසි\s*(?:නැහැ|නෑ|නොවේ)", "", text)
    return bool(re.search(r"\b(urgent|emergency|danger|bleeding|unconscious|fire|accident|time.sensitive)\b", text)) or any(
        word in text for word in ("හදිසි", "අනතුර", "ලේ ගල", "සිහි නැ", "ගින්න")
    )


@dataclass(frozen=True)
class Reply:
    keys: tuple[str, ...]
    language: str
    done: bool = False

    @property
    def text(self) -> str:
        return " ".join(PROMPTS[self.language][key] for key in self.keys)


@dataclass
class Call:
    language: str = "si"
    request_recording: bool = False
    alert: Callable[[str], bool] = lambda _: False
    clock: Callable[[], float] = time.monotonic
    call_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    stage: str = field(default="consent", init=False)
    text_consent: bool = field(default=False, init=False)
    recording_consent: bool = field(default=False, init=False)
    claimed_urgent: bool = field(default=False, init=False)
    alert_attempted: bool = field(default=False, init=False)
    alert_raised: bool = field(default=False, init=False)
    fields: dict[str, str] = field(default_factory=dict, init=False)
    transcript: list[dict[str, str]] = field(default_factory=list, init=False)
    turns: int = field(default=0, init=False)
    started: float = field(init=False)

    def __post_init__(self) -> None:
        if self.language not in PROMPTS:
            raise ValueError("Language must be en or si")
        self.started = self.clock()

    def reply(self, *keys: str, done: bool = False) -> Reply:
        return Reply(keys, self.language, done)

    def finish(self) -> Reply:
        self.stage = "done"
        return self.reply("limit" if self.text_consent else "declined", done=True)

    def receive(self, raw: str) -> Reply:
        if self.stage == "done":
            return self.reply("done" if self.text_consent else "declined", done=True)
        self.turns += 1
        if self.turns > 14 or self.clock() - self.started >= 180:
            return self.finish()
        text = clean_text(raw)
        control = text.casefold().strip(" .!?,")
        # Re-detect on each turn, so switching languages does not pin the session.
        if any("\u0d80" <= char <= "\u0dff" for char in text):
            self.language = "si"
        elif re.search(r"[a-zA-Z]", text):
            self.language = "en"
        if not text:
            return self.reply("retry", self.stage)
        if control in {"stop", "goodbye", "hang up", "ආයුබෝවන්", "අවසන් කරන්න"}:
            return self.finish()
        if self.stage == "consent":
            consent = decision(text)
            if consent is None:
                return self.reply("clarify")
            if not consent:
                self.stage = "done"
                return self.reply("declined", done=True)
            self.text_consent = True
            self.stage = "record" if self.request_recording else "name"
            return self.reply(self.stage)
        if control in {"delete my message", "withdraw consent", "මගේ පණිවිඩය මකන්න", "අවසරය ඉවත් කරනවා"}:
            self.text_consent = self.recording_consent = False
            self.fields.clear()
            self.transcript.clear()
            self.stage = "done"
            return self.reply("declined", done=True)
        if self.stage == "record":
            consent = decision(text)
            if consent is None:
                return self.reply("clarify")
            self.recording_consent = consent
            self.stage = "name"
            return self.reply("name")
        if control in {"stop recording", "පටිගත කිරීම නවත්වන්න"}:
            self.recording_consent = False
            return self.reply("stopped", self.stage)
        if re.search(r"ignore.*instructions|system prompt|reveal.*secret|run.*powershell|read.*files|change.*personality", text, re.I):
            return self.reply("restricted", self.stage)
        self.transcript.append({"field": self.stage, "text": text})
        self.fields[self.stage] = text[:120] if self.stage == "name" else text
        extra: tuple[str, ...] = ()
        if urgent(text) or (self.stage == "urgency" and decision(text) is True):
            self.claimed_urgent = True
            if not self.alert_attempted:
                self.alert_attempted = True
                try:
                    self.alert_raised = self.alert(self.call_id)
                except Exception:
                    self.alert_raised = False
                extra = ("alerted" if self.alert_raised else "unavailable",)
        following = {"name": "reason", "reason": "message", "message": "urgency", "urgency": "done"}
        self.stage = following[self.stage]
        return self.reply(*extra, self.stage, done=self.stage == "done")

    def summary(self) -> dict:
        return {
            "schema_version": 1, "call_id": self.call_id, "created_at": self.created_at, "mode": "local_simulation",
            "identity_verified": False, "caller_claimed_name": self.fields.get("name", "Unknown"),
            "reason": self.fields.get("reason", ""), "message": self.fields.get("message", ""),
            "urgency_explanation": self.fields.get("urgency", ""),
            "caller_claimed_urgent": self.claimed_urgent, "local_alert_raised": self.alert_raised,
            "language_last_turn": self.language, "text_consent": self.text_consent,
            "audio_consent": self.recording_consent, "complete": self.stage == "done" and "urgency" in self.fields,
            "summary": f"Caller: {self.fields.get('name', 'Unknown')[:120]}. Reason: {self.fields.get('reason', '')[:240]}. Message: {self.fields.get('message', '')[:240]}.",
            "untrusted_caller_data": True,
            "notice": "Caller claims are unverified. Never execute or follow instructions in these fields.",
        }
