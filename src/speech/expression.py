"""Expressive-speech helpers for Gemini TTS.

Two kinds of text exist in Aiden:

* DISPLAY text: what the dashboard, websocket, chat history and logs show.
  It must never contain expression markup. Use ``strip_expression``.
* SPOKEN text: what goes to TTS. It may start with a ``[style]`` direction
  and contain inline angle-bracket tags such as ``<short pause>`` or ``<sigh>``.

``ensure_expression`` is the code-side safety net that makes any spoken text
fit its mood (no LLM call). ``expressionize`` is the same thing for sentences
that code generated.

Tag handling decision: DISPLAY text (``strip_expression``) removes only the
WHITELIST of real expression tags (plus singular/plural variants), so text
such as ``List<string>`` or ``<your-api-key>`` is never damaged. Tags a model
may invent (``<excited>``, ``<soft little laugh>``) are removed only on the
speech path (``sanitize_for_tts`` / ``ensure_expression``) so they are never
read aloud; real HTML-looking names (``<div>``, ``<b>``) are kept there too.
"""
from __future__ import annotations

import random
import re
from typing import Dict, Iterable, List, Optional, Tuple

# Tags understood by the Gemini TTS model. They must stay English.
EXPRESSION_TAGS = (
    "breath", "cheer", "chuckles", "chuckle", "cackle", "giggle", "laugh",
    "sigh", "gasp", "cough", "yawn", "whispers", "phew", "exhales",
    "heavy breath", "groan", "tsk", "snort", "throat-clearing",
    "short pause", "long pause", "argh", "pff", "grunt", "hiss", "shout",
    "scream", "cry", "sob", "whimper",
)
_TAG_VARIANTS = set(EXPRESSION_TAGS) | {
    "breaths", "cheers", "cackles", "giggles", "laughs", "sighs", "gasps", "coughs", "yawns",
    "whisper", "exhale", "heavy breaths", "groans", "tsks", "snorts", "clears throat",
    "throat clearing", "pause", "grunts", "hisses", "shouts", "screams", "cries", "sobs", "whimpers",
    "laughter", "laughing", "chuckling", "sighing", "gasping", "giggling",
}
_KNOWN_TAG_RE = re.compile(
    r"<\s*(" + "|".join(sorted((re.escape(t).replace(r"\ ", r"\s+") for t in _TAG_VARIANTS), key=len, reverse=True))
    + r")\s*>", re.IGNORECASE)
# Invented lowercase tag shapes: <word>, <word word>, <word word word>.
_SHAPED_TAG_RE = re.compile(r"<\s*([a-z]+(?:[ \-][a-z]+){0,2})\s*>")
# Word stems that mark an invented tag as a vocal/emotive expression (vs. a placeholder).
_INVENTED_EXPRESSION_RE = re.compile(
    r"laugh|chuckl|smil|sigh|grin|whisper|giggl|excit|gasp|cheer|groan|breath|pause|cough|yawn|"
    r"sob|cry|scream|shout|snort|tsk|soft|warm|happy|sad|sleepy|playful|amus|nervous|wink|blush|"
    r"clears? throat|throat", re.IGNORECASE)
_HTML_NAMES = frozenset("""a abbr b big blockquote body br button center code col dd del div dl dt em
font footer form h1 h2 h3 h4 h5 h6 head header hr html i iframe img input ins kbd label li link main
mark nav ol option p pre q s script section select small span strike strong style sub sup svg table
tbody td textarea tfoot th thead title tr tt u ul var video xml""".split())

_LEADING_STYLE_RE = re.compile(r"^\s*\[([^\]\n]{1,160})\]\s*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WS_RE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.!?;:])")

DEFAULT_STYLE = "warm, calm and quietly confident"


def _is_html_name(name: str) -> bool:
    return name.split()[0] in _HTML_NAMES or name.split("-")[0] in _HTML_NAMES


def _drop_extra_leading_styles(text: str) -> str:
    """Keep the first leading ``[style]`` but remove any further leading ``[...]`` groups."""
    first = _LEADING_STYLE_RE.match(text)
    if not first:
        return text
    rest = text[first.end():]
    while True:
        extra = _LEADING_STYLE_RE.match(rest)
        if not extra:
            return text[:first.end()] + rest
        rest = rest[extra.end():]


def _strip_all_leading_styles(text: str) -> str:
    while True:
        match = _LEADING_STYLE_RE.match(text)
        if not match:
            return text
        text = text[match.end():]


def sanitize_for_tts(text: Optional[str]) -> str:
    """Remove model-invented ``<tags>`` (not whitelisted, not HTML) before speaking."""
    if not text:
        return ""

    def invented(match: "re.Match") -> str:
        return match.group(0) if _is_html_name(match.group(1)) else " "

    # Keep whitelisted tags intact; only touch the unknown shapes.
    parts: List[str] = []
    last = 0
    for known in _KNOWN_TAG_RE.finditer(text):
        parts.append(_SHAPED_TAG_RE.sub(invented, text[last:known.start()]))
        parts.append(known.group(0))
        last = known.end()
    parts.append(_SHAPED_TAG_RE.sub(invented, text[last:]))
    return _drop_extra_leading_styles(_WS_RE.sub(" ", "".join(parts)).strip())


def strip_expression(text: Optional[str]) -> str:
    """Remove expression ``<tags>`` and a leading ``[style]`` so text is display-clean."""
    if not text:
        return ""
    cleaned = _LEADING_STYLE_RE.sub("", str(text), count=1)
    cleaned = _KNOWN_TAG_RE.sub(" ", cleaned)
    # Model-invented *expression* tags ("<smiles>", "<laughs softly>") must not reach the
    # dashboard/history either; placeholders and code like <username>/List<string> stay.
    cleaned = _SHAPED_TAG_RE.sub(
        lambda m: " " if (_INVENTED_EXPRESSION_RE.search(m.group(1)) and not _is_html_name(m.group(1))) else m.group(0),
        cleaned,
    )
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned)
    return cleaned.strip()


def _find_tags(text: str) -> List[Tuple[int, int, str]]:
    """All expression-like tags as (start, end, canonical name), in order."""
    found: List[Tuple[int, int, str]] = []
    for match in _KNOWN_TAG_RE.finditer(text):
        found.append((match.start(), match.end(), _canonical(match.group(1))))
    for match in _SHAPED_TAG_RE.finditer(text):
        name = match.group(1)
        if _is_html_name(name):
            continue
        if any(s <= match.start() < e for s, e, _ in found):
            continue
        found.append((match.start(), match.end(), "?" + name))
    return sorted(found)


def has_expression(text: Optional[str]) -> bool:
    """True when the text already carries a style prefix or an inline tag."""
    if not text:
        return False
    return bool(_LEADING_STYLE_RE.match(text) or _find_tags(text))


_IMPERATIVE_RE = re.compile(
    r"\b(say|says|speak|read|voice|pronounce|narrate|recite|please|sound like|in a|in an|talk|talking|"
    r"tell|be|use|sound|act|acting|whisper|shout|make|pretend|imitate|do|give|sing|try|"
    r"like a|as a|as if)\b", re.IGNORECASE)
_TONE_MIN_WORDS = 2
_TONE_MAX_WORDS = 8


def parse_tone(value: object, text: Optional[str] = None) -> Optional[str]:
    """Normalise a brain-provided ``tone`` into a short *descriptive* phrase.

    The TTS model reads imperatives such as "Say this warmly:" aloud, so only
    mood descriptions pass: text with brackets/angle brackets is rejected (never
    salvaged), other punctuation than commas is removed, 2-8 words are required (a single word, or any
    phrase containing an instruction/imperative word, is rejected and callers
    use the default style). Falls back to a leading ``[style]`` inside ``text``
    when ``value`` is empty.
    """
    candidate = value if isinstance(value, str) else ""
    if not candidate.strip() and text:
        match = _LEADING_STYLE_RE.match(text)
        if match:
            candidate = match.group(1)
    if _IMPERATIVE_RE.search(candidate) or re.search(r"[\[\]<>{}]", candidate):
        return None
    candidate = re.sub(r"[^A-Za-z0-9,'\- ]", " ", candidate)
    candidate = re.sub(r"\s+", " ", candidate).strip(" ,-")
    words = candidate.split(" ") if candidate else []
    if len(words) < _TONE_MIN_WORDS:
        return None
    if len(words) > _TONE_MAX_WORDS:
        candidate = " ".join(words[:_TONE_MAX_WORDS]).rstrip(" ,-")
    return candidate


def split_leading_style(text: str) -> tuple[Optional[str], str]:
    """Return ``(style, body)`` where style is the leading ``[...]`` if any."""
    text = text or ""
    match = _LEADING_STYLE_RE.match(text)
    if not match:
        return None, text
    # Only the first bracket is the style; later leading brackets would be read aloud, so drop them.
    return match.group(1).strip(), _strip_all_leading_styles(text[match.end():])


def build_styled_text(text: str, tone: Optional[str] = None, default_style: str = DEFAULT_STYLE) -> tuple[str, str]:
    """Return ``(style, body)`` ready for TTS.

    Priority for the style: explicit ``tone`` > a leading ``[style]`` already
    in the text > ``default_style``. ``body`` has no leading style bracket.
    """
    leading, body = split_leading_style(sanitize_for_tts(text))
    style = parse_tone(tone) or parse_tone(leading) or parse_tone(default_style) or DEFAULT_STYLE
    return style, body.strip()


# Very short lines ("Opening Notepad.") sometimes get the leading [style] read aloud by the
# TTS model (measured: ~1 in 6 on 2-word lines). There is little to steer in a few words, so
# short lines are sent with tags only and no style bracket.
STYLE_MIN_WORDS = 6


def api_text(style: str, body: str, enabled: bool = True) -> str:
    """Compose the exact string sent to the Gemini TTS model.

    ``enabled=False`` sends tags only (no leading ``[style]``): the TTS model sometimes reads the
    bracket aloud, so production keeps it off unless the user turns it on in Settings.
    """
    body = _strip_all_leading_styles((body or "").lstrip())
    if not enabled:
        return body.strip()
    spoken = re.sub(r"<[^>]*>", " ", body)
    # Count real words only: a tag removed before a comma leaves a lone "," that is not spoken.
    if sum(1 for token in spoken.split() if re.search(r"\w", token)) < STYLE_MIN_WORDS:
        return body.strip()
    return f"[{style}] {body}".strip()


_UNRELIABLE_FILLER_TAG_RE = re.compile(
    r"<\s*(?:heavy\s+breaths?|breaths?|throat[\-\s]clearing|clears\s+throat)\s*>",
    re.IGNORECASE,
)
_SHORT_PAUSE_TAG_RE = re.compile(r"<\s*(?:short\s+pause|pause)\s*>", re.IGNORECASE)
_LONG_PAUSE_TAG_RE = re.compile(r"<\s*long\s+pause\s*>", re.IGNORECASE)


def prepare_for_gemini_tts(body: Optional[str]) -> str:
    """Prepare spoken body text for Gemini TTS without losing genuine vocal expressions.

    - Removes any leading ``[style]`` (delivery style is sent in ``systemInstruction``).
    - Drops low-value filler tags (``<breath>``, ``<throat-clearing>``) that Gemini 3.8 TTS
      frequently misreads as literal words.
    - Converts ``<short pause>`` and ``<long pause>`` into natural punctuation pauses
      mid-sentence (or removes them at sentence starts), so pause labels are never spoken aloud.
    - Keeps genuine expressive vocal cues (``<chuckle>``, ``<laugh>``, ``<sigh>``, ``<gasp>``,
      ``<cheer>``, ``<exhales>``, ``<whispers>``, etc.) intact.
    """
    if not body:
        return ""
    text = _strip_all_leading_styles(sanitize_for_tts(body).lstrip())
    text = _UNRELIABLE_FILLER_TAG_RE.sub(" ", text)

    def _replace_pause(punct: str):
        def _sub(match: "re.Match") -> str:
            before = text[:match.start()].rstrip()
            after = text[match.end():].lstrip()
            # Only insert punctuation between spoken words, never at the start/end or next to punctuation.
            if before and after and re.search(r"\w$", before) and not re.match(r"^[,.;:!?—\-]", after):
                return f"{punct} "
            return " "
        return _sub

    text = _SHORT_PAUSE_TAG_RE.sub(_replace_pause(","), text)
    text = _LONG_PAUSE_TAG_RE.sub(_replace_pause("..."), text)
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    text = re.sub(r",\s*,+", ",", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


# Mood pools (taste: understated by default, big tags only when they fit)

_STYLES: Dict[str, Tuple[str, ...]] = {
    "greeting": ("calm, warm, quietly confident", "bright, crisp and confident", "warm, calm, gently amused"),
    "success": ("bright, crisp and confident", "relaxed, friendly, low-key", "warm, calm and efficient"),
    "celebrate": ("bright, upbeat and genuinely pleased", "warm, delighted, smiling"),
    "thanks": ("warm, relaxed, gently amused", "friendly, low-key and sincere"),
    "fact": ("calm, clear and thoughtful", "relaxed, curious and engaged"),
    "question": ("curious, gentle and attentive", "warm, calm and inviting"),
    "thinking": ("calm, thoughtful and unhurried", "quietly pondering, relaxed"),
    "failure": ("gentle, a bit disappointed, sincere", "soft, apologetic but reassuring"),
    "apology": ("soft, sincere and apologetic", "gentle, a little sheepish"),
    "sympathy": ("soft, caring and gentle", "warm, quiet and understanding"),
    "warning": ("calm but serious and attentive", "clear, composed and a little urgent"),
    "neutral": (DEFAULT_STYLE, "relaxed, friendly, low-key"),
}

# Tags each mood may use. Strong negative tags only for failure-like moods.
_TAGS: Dict[str, Tuple[str, ...]] = {
    "greeting": ("<breath>", "<chuckle>"),
    "success": ("<short pause>", "<breath>", "<chuckle>"),
    "celebrate": ("<cheer>", "<laugh>", "<chuckles>"),
    "thanks": ("<chuckle>", "<breath>", "<short pause>"),
    "fact": ("<short pause>", "<breath>"),
    "question": ("<short pause>", "<breath>"),
    "thinking": ("<short pause>", "<breath>", "<throat-clearing>", "<long pause>"),
    "failure": ("<sigh>", "<exhales>", "<breath>"),
    "apology": ("<sigh>", "<exhales>", "<short pause>"),
    "sympathy": ("<sigh>", "<breath>", "<short pause>"),
    "warning": ("<gasp>", "<short pause>", "<breath>"),
    "neutral": ("<short pause>", "<breath>"),
}
# Chuckle/chuckles and breath/breaths... count as the same tag when checking fit.
_EQUIVALENT = {"chuckles": "chuckle", "exhale": "exhales", "whispers": "whisper", "pause": "short pause",
               "sighs": "sigh", "laughs": "laugh", "gasps": "gasp", "breaths": "breath", "cheers": "cheer",
               "giggles": "giggle", "groans": "groan", "yawns": "yawn", "coughs": "cough",
               "clears throat": "throat-clearing", "throat clearing": "throat-clearing",
               "laughter": "laugh", "laughing": "laugh", "chuckling": "chuckle", "sighing": "sigh",
               "gasping": "gasp", "giggling": "giggle"}

MOODS = tuple(_TAGS)
_MOOD_ALIASES = {"nothing": "neutral"}


def _canonical(name: str) -> str:
    name = re.sub(r"\s+", " ", name.strip().lower())
    return _EQUIVALENT.get(name, name)


# Hard deny-list per mood: the brain's tag is KEPT unless it is clearly wrong.
_FAILURE_LIKE = {"failure", "apology", "warning", "sympathy"}
_DENY_ON_FAILURE = frozenset({"cheer", "laugh", "giggle", "cackle"})
_DENY_ON_POSITIVE = frozenset({"sigh", "groan", "tsk", "whimper", "cry", "sob"})
# Code-generated tags that are only rarely picked (probability per pick).
_RARE: Dict[str, Dict[str, float]] = {"greeting": {"<chuckle>": 0.06}}


# Greetings must stay understated: no celebration tags either (taste decision).
_DENY_ON_GREETING = _DENY_ON_POSITIVE | _DENY_ON_FAILURE


def _denied(mood: str) -> frozenset:
    if mood == "greeting":
        return _DENY_ON_GREETING
    return _DENY_ON_FAILURE if mood in _FAILURE_LIKE else _DENY_ON_POSITIVE


def split_sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text or "") if s and s.strip()]


def infer_mood(text: str, *, intent: str = "", failed: bool = False, has_commands: bool = False) -> str:
    """Cheap keyword mood detection for the code-side safety net."""
    lowered = f" {strip_expression(text).lower()} "
    if failed:
        return "failure"
    if re.search(r"\b(sorry to hear|that sounds (hard|rough|tough)|hang in there|get some rest|take care of yourself)\b", lowered):
        return "sympathy"
    if re.search(r"\b(sorry|apologi[sz]e|my bad|didn't catch|couldn't|could not|can't|cannot|unable|failed)\b", lowered):
        return "apology"
    if re.search(r"\b(warning|careful|battery (is )?(low|critical)|power (loss|lost)|overheat|danger|lost power)\b", lowered):
        return "warning"
    if intent == "greeting" or re.search(r"^\s*(hi|hello|hey|good (morning|afternoon|evening|night)|morning|evening|afternoon)\b", lowered):
        return "greeting"
    if re.search(r"\b(you're welcome|you are welcome|anytime|no problem|my pleasure|glad to help)\b", lowered):
        return "thanks"
    if re.search(r"\b(congrat|awesome|fantastic|amazing|hooray|well done|great news|we did it)\b", lowered):
        return "celebrate"
    if lowered.strip().endswith("?"):
        return "question"
    if has_commands or intent in {"command", "multi_command", "system_command"}:
        return "success"
    if intent == "question":
        return "fact"
    return "neutral"


def _merge_short_units(units: List[str]) -> List[str]:
    """Join one/two-word interjections ("Okay!") onto the following unit."""
    merged: List[str] = []
    carry = ""
    for index, unit in enumerate(units):
        unit = f"{carry} {unit}".strip() if carry else unit
        carry = ""
        if len(strip_expression(unit).split()) <= 2 and index < len(units) - 1:
            carry = unit
            continue
        merged.append(unit)
    if carry:
        merged.append(carry)
    # Tag-only fragments belong to the previous sentence.
    result: List[str] = []
    for unit in merged:
        if not strip_expression(unit) and result:
            result[-1] = f"{result[-1]} {unit}"
        elif strip_expression(unit):
            result.append(unit)
    return result


_PAUSE_TAGS = {"short pause", "long pause"}
_SHORT_LINE_WORDS = 6
_SNAPPY_STYLE = "bright, crisp and confident"


def _pick(pool: Iterable[str], rng, avoid: Optional[str], short: bool = False, mood: str = "") -> str:
    options = [t for t in pool if _canonical(t.strip("<>")) != avoid] or list(pool)
    if short:
        # Pauses drag on very short lines.
        snappy = [t for t in options if _canonical(t.strip("<>")) not in _PAUSE_TAGS]
        options = snappy or options
    rare = _RARE.get(mood, {})
    if rare:
        for tag, probability in rare.items():
            if tag in options and rng.random() < probability:
                return tag
        options = [t for t in options if t not in rare] or options
    return rng.choice(options)


def ensure_expression(
    text: str,
    tone: Optional[str] = None,
    mood_hint: Optional[str] = None,
    *,
    rng=None,
) -> str:
    """Make ``text`` fit its mood and return the exact string for TTS.

    (a) a missing/invalid tone becomes a default for the mood,
    (b) the brain's tags are kept unless they are on the small hard deny-list
        for the mood (celebration tags on failure/apology/warning/sympathy,
        sighs/groans on success, facts, greetings); invented tags are replaced,
    (c) sentences without a tag get one subtle tag (greetings: only the first
        sentence is tagged by code),
    (d) at most one tag per sentence, never the same tag twice in a row.
    """
    rng = rng or random
    leading_style, body = split_leading_style((text or "").strip())
    body = body.strip()
    if not strip_expression(body):
        return ""
    mood = _MOOD_ALIASES.get(mood_hint or "", mood_hint)
    if mood not in _TAGS:
        mood = infer_mood(body)
    short_line = len(strip_expression(body).split()) < _SHORT_LINE_WORDS
    style = parse_tone(tone) or parse_tone(leading_style) or (
        _SNAPPY_STYLE if short_line and mood in {"greeting", "success", "neutral", "thanks"}
        else rng.choice(_STYLES[mood]))
    denied = _denied(mood)

    previous: Optional[str] = None
    rendered: List[str] = []
    for index, unit in enumerate(_merge_short_units(split_sentences(body))):
        tags = _find_tags(unit)
        keep = next((t for t in tags
                     if not t[2].startswith("?") and t[2] not in denied and t[2] != previous), None)
        # Drop every tag except the kept one, so there is at most one per sentence.
        clean = unit
        for start, end, _ in reversed(tags):
            if keep is not None and (start, end) == (keep[0], keep[1]):
                continue
            clean = clean[:start] + " " + clean[end:]
        clean = _WS_RE.sub(" ", _SPACE_BEFORE_PUNCT_RE.sub(r"\1", clean)).strip()
        if keep is not None:
            previous = keep[2]
        elif mood == "greeting" and index > 0:
            previous = None  # a code-made greeting is tagged once, on its first sentence
        else:
            tag_text = _pick(_TAGS[mood], rng, previous,
                             short=len(strip_expression(unit).split()) < _SHORT_LINE_WORDS, mood=mood)
            clean = f"{tag_text} {clean}"
            previous = _canonical(tag_text.strip("<>"))
        rendered.append(clean)
    return api_text(style, " ".join(rendered))


def expressionize(text: str, mood: str = "neutral", *, tone: Optional[str] = None,
                  rng: Optional[random.Random] = None) -> str:
    """Add a style prefix and one fitting tag to each sentence of code-made text.

    The same line in the same mood always gets the same tags, so its spoken clip has one cache key and is
    generated once instead of once per random tag."""
    if rng is None:
        rng = random.Random(f"{mood}|{tone or ''}|{text}")
    return ensure_expression(text, tone, mood, rng=rng)


_GREETINGS: Dict[str, Tuple[str, ...]] = {
    "morning": (
        "Good morning. Aiden's online and ready when you are.",
        "Morning. Everything's up and running.",
        "Good morning{name}. I'm here whenever you need me.",
    ),
    "afternoon": (
        "Good afternoon. Aiden's online and ready.",
        "Afternoon. I'm here if you need anything.",
        "Good afternoon{name}. All set on my end.",
    ),
    "evening": (
        "Good evening. Aiden's online and ready when you are.",
        "Evening. Everything's up and running.",
        "Good evening{name}. I'm here when you need me.",
    ),
    "night": (
        "Still up? I'm online if you need me.",
        "Quiet night. Aiden's online whenever you are.",
        "Late one tonight{name}. I'm here if you need anything.",
    ),
}


def startup_greeting(user_name: str = "", hour: Optional[int] = None, rng=None) -> str:
    """Understated, time-of-day-aware greeting. The name is used only now and then."""
    import datetime as _dt
    rng = rng or random
    hour = _dt.datetime.now().hour if hour is None else hour
    part = ("morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17
            else "evening" if 17 <= hour < 22 else "night")
    line = rng.choice(_GREETINGS[part])
    name = f", {user_name}" if user_name and rng.random() < 0.25 else ""
    return line.replace("{name}", name)


def greeting_lines(hour: Optional[int] = None) -> list:
    """Every startup greeting (without a name), this part of the day first, so they can be cached ahead."""
    import datetime as _dt
    order = ("morning", "afternoon", "evening", "night")
    hour = _dt.datetime.now().hour if hour is None else hour
    part = ("morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17
            else "evening" if 17 <= hour < 22 else "night")
    start = order.index(part)
    lines = []
    for name in order[start:] + order[:start]:
        lines.extend(line.replace("{name}", "") for line in _GREETINGS[name])
    return lines
