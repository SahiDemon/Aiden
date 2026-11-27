"""Run with python -m src.receptionist; the normal Aiden launcher is unchanged."""
from __future__ import annotations

import argparse
import asyncio
import json
import queue
import sys
import threading
import time
from pathlib import Path

from .audio import LocalVoice, prepare_voices, wav_bytes
from .core import Call, Reply
from .storage import Inbox

ROOT = Path(__file__).resolve().parents[2]


def read_line(prompt: str, deadline: float) -> str:
    """Bound owner/caller input waits without blocking shutdown on a console read."""
    print(prompt, end="", flush=True)
    result: queue.Queue[str] = queue.Queue(maxsize=1)
    threading.Thread(target=lambda: result.put(sys.stdin.readline()), daemon=True).start()
    try:
        value = result.get(timeout=max(0.01, deadline - time.monotonic()))
    except queue.Empty as exc:
        raise TimeoutError from exc
    if not value:
        raise EOFError
    return value.rstrip("\r\n")


def notify(inbox: Inbox, call_id: str, kind: str) -> bool:
    if not inbox.reserve_alert(call_id):
        return False
    print(f"\n[OWNER NOTIFICATION] {kind}. Review the local receptionist inbox. Caller identity and urgency are unverified.", flush=True)
    if sys.platform == "win32" and sys.stdout.isatty():
        import ctypes
        ctypes.windll.user32.MessageBeep(0x00000030)
    return True


def simulate(args: argparse.Namespace, inbox: Inbox) -> int:
    if args.voice:
        print("Experimental local voice simulation. Sinhala/mixed-language recognition has not passed acceptance tests. No telephone is connected.", flush=True)
    voice = LocalVoice(args.model, args.assets, args.input_device, args.output_device) if args.voice else None
    call = Call(language=args.language, request_recording=args.record, alert=lambda ident: notify(inbox, ident, "Urgent caller claim"))
    pcm_parts: list[bytes] = []
    deadline = time.monotonic() + 180

    def persist() -> bool:
        if not call.text_consent:
            pcm_parts.clear()
            inbox.delete(call.call_id)
            return False
        if not call.recording_consent:
            pcm_parts.clear()
        recording = wav_bytes(b"".join(pcm_parts)) if pcm_parts else None
        return inbox.save(call, recording)

    def output(reply: Reply) -> None:
        print(f"\nAiden: {reply.text}", flush=True)
        if voice:
            voice.speak(reply, deadline)

    try:
        output(call.reply("consent"))
        while call.stage != "done":
            if time.monotonic() >= deadline:
                reply = call.finish()
            else:
                before_recording = call.recording_consent
                if voice:
                    read_line("Press Enter, then speak for up to 12 seconds: ", deadline)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    text, pcm = voice.listen(min(12, remaining))
                else:
                    text = read_line("Caller: ", deadline)
                    pcm = b""
                reply = call.receive(text)
                if before_recording and call.recording_consent:
                    pcm_parts.append(pcm)
            persist()  # Do not promise a saved message until storage succeeds.
            output(reply)
        if call.text_consent:
            notify(inbox, call.call_id, "New receptionist message")
            print(json.dumps(call.summary(), ensure_ascii=False, indent=2))
        return 0
    except (KeyboardInterrupt, EOFError, TimeoutError):
        call.finish()
        persist()
        if call.text_consent:
            notify(inbox, call.call_id, "Partial receptionist message")
        print("\nSimulation ended. Consented partial messages remain in the local inbox.")
        return 0
    finally:
        if voice:
            voice.close()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Aiden receptionist: restricted local simulation; no phone calls or cloud caller processing.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="Simulate a call with typed answers (default)")
    mode.add_argument("--voice", action="store_true", help="Use local Whisper and microphone/speakers")
    mode.add_argument("--prepare-voices", action="store_true", help="Generate fixed public phrases using online Edge TTS; sends no caller or owner information")
    mode.add_argument("--devices", action="store_true", help="List audio devices without recording")
    mode.add_argument("--inbox", action="store_true", help="Read consented summaries locally")
    mode.add_argument("--delete", metavar="CALL_ID", help="Delete a saved call, transcript and optional recording")
    parser.add_argument("--language", choices=("si", "en"), default="si")
    parser.add_argument("--record", action="store_true", help="Ask caller for separate audio consent; disabled by default")
    parser.add_argument("--model", type=Path, default=ROOT / ".local/receptionist/models/small")
    parser.add_argument("--assets", type=Path, default=ROOT / ".local/receptionist/voices")
    parser.add_argument("--database", type=Path, default=ROOT / ".local/receptionist/inbox.sqlite3")
    parser.add_argument("--input-device", type=int)
    parser.add_argument("--output-device", type=int)
    args = parser.parse_args()
    if args.record and not args.voice:
        parser.error("--record requires --voice")
    try:
        if args.prepare_voices:
            asyncio.run(prepare_voices(args.assets))
            return 0
        if args.devices:
            import sounddevice as sd
            print(sd.query_devices())
            return 0
        inbox = Inbox(args.database)
        try:
            if args.inbox:
                print(json.dumps(inbox.list_calls(), ensure_ascii=False, indent=2))
                return 0
            if args.delete:
                print("Deleted." if inbox.delete(args.delete) else "Call not found.")
                return 0
            return simulate(args, inbox)
        finally:
            inbox.close()
    except Exception as exc:
        # Avoid putting caller data or a provider's detailed exception in shared logs.
        from src.utils.logger import get_logger
        get_logger("aiden.receptionist").error("Receptionist stopped (%s); no privileged actions were requested", type(exc).__name__)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        else:
            print("Receptionist could not continue or save the message. Check local audio/model/storage setup.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
