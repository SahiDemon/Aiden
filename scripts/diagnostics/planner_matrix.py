"""Run spoken phrases through Aiden's real two-pass planner and check the commands it plans.

Nothing is executed: the planner's JSON is only inspected. It uses your configured LLM key and the real
installed-app / running-process context of this PC, so results depend on what is installed here.

    python scripts/diagnostics/planner_matrix.py                # whole matrix
    python scripts/diagnostics/planner_matrix.py --only jellyfin
    python scripts/diagnostics/planner_matrix.py --env F:/GitHub/Aiden/.env

Each case lists what must hold. `types` is the exact ordered list of command types; the other keys are
substring checks on the JSON of the command at the same position (case-insensitive).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# (phrase, expectation). An expectation is {"types": [...], "has": [[substr, ...] per command]} or {"none": True}
# meaning "no commands at all" (a question back to the user).
OPEN = "launch_app"
WEB = "shell_command"
MEDIA = "media_control"
KILL = "kill_process"

MATRIX: List[Dict[str, Any]] = [
    # ---- open: installed apps beat websites
    {"say": "open jellyfin", "types": [OPEN], "has": [["jellyfin"]]},
    {"say": "Open jellyfin.", "types": [OPEN], "has": [["jellyfin"]]},
    {"say": "Just open the jellyfin for me.", "types": [OPEN], "has": [["jellyfin"]]},
    {"say": "can you open jellyfin", "types": [OPEN], "has": [["jellyfin"]]},
    {"say": "open jellyfish", "types": [OPEN], "has": [["jelly"]]},
    {"say": "launch spotify", "types": [OPEN], "has": [["spotify"]]},
    {"say": "open steam", "types": [OPEN], "has": [["steam"]]},
    {"say": "open discord", "types": [OPEN], "has": [["discord"]]},
    {"say": "open notepad", "types": [OPEN], "has": [["notepad"]]},
    {"say": "open calculator", "types": [OPEN], "has": [["calc"]]},
    # ---- open: websites only when there is no app / the user says so
    {"say": "open youtube", "types": [WEB], "has": [["youtube.com"]]},
    {"say": "open gmail", "types": [WEB], "has": [["mail.google.com"]]},
    {"say": "open the jellyfin website", "types": [WEB], "has": [["jellyfin.org"]]},
    # ---- open: several things in one sentence
    {"say": "open youtube and jellyfin", "types": [WEB, OPEN], "has": [["youtube.com"], ["jellyfin"]]},
    {"say": "open spotify and steam", "types": [OPEN, OPEN], "has": [["spotify"], ["steam"]]},
    {"say": "open jellyfin and spotify", "types": [OPEN, OPEN], "has": [["jellyfin"], ["spotify"]]},
    # ---- open: unknown things ask instead of guessing a download page
    {"say": "open fooblatzz", "none": True},
    # ---- play: needs a provider or a title, never a website
    {"say": "play friends on jellyfin", "types": [MEDIA], "has": [["jellyfin", "friends"]]},
    {"say": "play despacito on spotify", "types": [MEDIA], "has": [["spotify", "despacito"]]},
    {"say": "pause jellyfin", "types": [MEDIA], "has": [["pause", "jellyfin"]]},
    {"say": "resume spotify", "types": [MEDIA], "has": [["resume", "spotify"]]},
    {"say": "open jellyfin and play friends", "contains_types": [MEDIA], "forbid": [WEB]},
    # ---- close: never launches, never opens a page
    {"say": "close jellyfin", "forbid": [OPEN, WEB, MEDIA]},
    {"say": "close notepad", "forbid": [OPEN, WEB, MEDIA]},
    {"say": "close spotify and discord", "forbid": [OPEN, WEB, MEDIA]},
    {"say": "kill chrome", "forbid": [OPEN, WEB, MEDIA]},
    # ---- unrelated things must still work
    {"say": "search for cute cats", "types": [WEB], "has": [["google.com/search"]]},
    {"say": "turn off the fan", "types": ["fan_control"]},
]


def judge(case: Dict[str, Any], commands: List[Dict[str, Any]]) -> str:
    """'' when the case passes, otherwise the reason it failed."""
    types = [str(c.get("type")) for c in commands]
    if case.get("none"):
        return "" if not commands else f"expected no commands, got {types}"
    if "types" in case and types != case["types"]:
        return f"expected types {case['types']}, got {types}"
    if "contains_types" in case:
        missing = [t for t in case["contains_types"] if t not in types]
        if missing:
            return f"missing {missing} in {types}"
    forbidden = [t for t in case.get("forbid", []) if t in types]
    if forbidden:
        return f"planned forbidden {forbidden}"
    for index, needles in enumerate(case.get("has", [])):
        blob = json.dumps(commands[index] if index < len(commands) else {}).lower()
        for needle in needles:
            if needle.lower() not in blob:
                return f"command {index + 1} lacks {needle!r}: {blob[:160]}"
    return ""


async def plan(llm, manager, text: str) -> Dict[str, Any]:
    """The assistant's two passes, without any execution."""
    context = await manager.get_context()
    first = await llm.chat(await manager.build_messages(text, context, needs_context=None))
    needs = (first or {}).get("needs_context") or []
    if not needs:
        return first or {}
    second = await llm.chat(await manager.build_messages(text, context, needs_context=needs))
    return second or first or {}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default=str(ROOT / ".env"), help="path to the .env that holds the LLM key")
    parser.add_argument("--only", default="", help="only phrases containing this text")
    parser.add_argument("--repeat", type=int, default=1, help="plan each phrase this many times (the model is not deterministic)")
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(args.env)  # keys stay in the environment; nothing is printed

    from src.core.context_manager import get_context_manager
    from src.utils.config import get_settings

    provider = get_settings().app.llm_provider
    if provider == "gemini":
        from src.ai.gemini_client import get_gemini_client as factory
    elif provider == "groq":
        from src.ai.groq_client import get_groq_client as factory
    else:
        from src.ai.ollama_client import get_ollama_client as factory
    llm = await factory()
    manager = get_context_manager()

    cases = [c for c in MATRIX if args.only.lower() in c["say"].lower()]
    failures = 0
    for case in cases:
        wins, reasons = 0, []
        for _ in range(max(1, args.repeat)):
            try:
                result = await plan(llm, manager, case["say"])
                reason = judge(case, result.get("commands") or [])
                said = str(result.get("response", ""))[:120]
            except Exception as exc:  # a failing call is a failing run
                reason, said = f"error: {exc}", ""
            if reason:
                reasons.append((reason, said))
            else:
                wins += 1
        total = max(1, args.repeat)
        mark = "PASS" if wins == total else "FAIL"
        print(f"{mark}  {case['say']!r}" + (f"  ({wins}/{total})" if total > 1 else ""))
        if wins != total:
            failures += 1
            print(f"      {reasons[0][0]}")
            print(f"      said: {reasons[0][1]!r}")
    print(f"\n{len(cases) - failures}/{len(cases)} passed (provider: {provider})")
    return 1 if failures else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    raise SystemExit(asyncio.run(main()))
