# Live mode (Gemini Live realtime voice)

Live mode is a separate, explicitly started voice session in the dashboard (**Live** in the sidebar). It is not connected to the wake word, hotkey, or the normal listen -> transcribe -> plan -> speak pipeline in `src/core/assistant.py`. While a Live session runs it owns the conversation: you talk, Aiden answers in a natural voice, you can interrupt at any time, and Aiden acts on commands immediately.

## How it works
Browser microphone (16 kHz PCM16 via an AudioWorklet) -> `wss://<host>/api/v1/live/ws` (FastAPI) -> Gemini Live (`google-genai`). Aiden's voice returns as 24 kHz PCM16 and plays in the browser. The Gemini API key stays on the PC. Tools run on the PC through the same `CommandExecutor` the normal assistant uses.

Gemini can call tools asynchronously (`NON_BLOCKING`), so "open Notepad" launches the app at once while Aiden keeps talking. Web search uses Gemini's Google Search grounding.

## Using it
1. Open the dashboard, choose **Live**, pick a model and voice, press **Go live**, and allow the microphone. A browser needs HTTPS or `localhost` for the microphone, so remote use goes through the HTTPS tunnel.
2. Talk. Interrupt whenever you like. **Mute** (Space) stops sending audio; **Stop** (Esc) ends the session and billing.
3. The session ends by itself on the time limit, after quiet time, when today's budget is used up, or when the tab closes.

## Settings (`.env`)
| Variable | Default | Meaning |
|---|---|---|
| `LIVE_ENABLED` | `true` | Kill switch for the endpoint. A session only starts when you press Go live. |
| `LIVE_MODEL` | `gemini-3.8-live` | Also available: `gemini-3.8-live-extended-thinking`, `gemini-3.1-flash-live-preview` (legacy, no async tools). |
| `LIVE_VOICE` | `Fola` | Any Gemini voice name (Fola, Sulafat, Achird, Aoede, Puck, Kore, ...). |
| `LIVE_MAX_SESSION_MINUTES` | `15` | Hard cap per session. |
| `LIVE_IDLE_TIMEOUT_SECONDS` | `90` | Ends a session with no speech, replies or tool calls. |
| `LIVE_DAILY_BUDGET_USD` | `2.0` | Daily spend cap, stored in `src/temp/live_usage.json`. Warns at 80%. |
| `LIVE_ALLOWED_ORIGINS` | empty | Extra browser origins allowed to open the Live websocket. |
| `LIVE_PRICE_*_PER_M` | 3 / 12 / 0.75 / 4.5 | USD per million tokens (audio in/out, text in/out), used for the estimate. |

It uses `GEMINI_API_KEY` (or `_1`..`_3`). The `google-genai` package is required.

## Cost
Audio is about $3 per 1M tokens in and $12 per 1M out, so a typical conversation is a few cents per minute. The dashboard shows a running estimate and today's spend. The figure is an estimate from Gemini's usage metadata, not an invoice.

## Tools available
Everything the normal assistant can do: `launch_app`, `kill_process`, `system_command` (lock, shutdown, restart, sleep, hibernate, empty_recycle_bin), `system_control` (Wi-Fi, Bluetooth, airplane mode, power plan, brightness, audio, battery/CPU/GPU), `media_control` (Spotify, Jellyfin, YouTube, YouTube Music), `fan_control`, `scheduled_command` (delayed actions), `cancel_timer`, `wake_word_control`, `ups_control`, `shell_command`, `self_termination`, `restart_application`. Helpers: `get_pc_context` (installed apps and running processes), `get_active_timers`, `get_current_time`. Plus Google Search.

## Safety
- Every call is validated with the assistant's `_validated_ai_commands`, and power/exit actions must match what you actually said (`remove_unrequested_system_commands` against the live transcript).
- Shutdown, restart, sleep, hibernate, emptying the Recycle Bin (including delayed versions; the command that will actually run is the one gated), closing programs, shell commands and quitting/restarting Aiden need a confirmation bound to the exact command and valid for 30 seconds. Power actions and the Recycle Bin accept a short spoken "yes" (only an affirmative, at most four words) or the on-screen button. Closing programs, shell commands and quitting/restarting Aiden accept ONLY the on-screen Confirm button, which shows the full command, starts on Cancel and arms after a short delay. Commands with control characters or long whitespace runs are rejected.
- Lock, launching apps, media, fan, volume and timers run immediately, but only after strict server-side parameter checks: unknown keys are rejected, actions and targets must be in the declared lists, numbers are range-checked, and free text (titles, names) must be plain (no control, hidden or direction-changing Unicode characters). `launch_app` only opens apps that resolve to a known one: Aiden's alias table, the installed-apps list (the same sources the normal assistant uses) or a `steam://run/<id>` link. The name is resolved in the Live layer first and the resolved canonical name is what runs; an unresolved name returns "app not found" and is never passed to the launcher (which would otherwise try it as a shell command). Names with options or arguments (`-x`, `/x`), system tools (shutdown, powershell, cmd, wsl, taskkill, ...) and non-ASCII look-alike letters are refused. Fan settings must match the control (power/osc on or off, speed 1-3, timer 0.5-7.5 or off, mode normal/nature/sleep). The same checks apply to a command nested in a scheduled request. Executor aliases such as `clear_recycle_bin` are mapped to the canonical action before gating, and unknown power aliases (`reboot`, `suspend`, ...) are refused.
- Remote access: `/api/v1/live/*` (HTTP and WebSocket) sits behind `AccessControlMiddleware`. Tunnel traffic needs a Cloudflare Access JWT or `API_AUTH_TOKEN`; otherwise 403. The WebSocket also checks `Origin` against a fixed allow-list: localhost on the real port, `API_CORS_ORIGINS` and `LIVE_ALLOWED_ORIGINS` (e.g. this PC's own MagicDNS name). No `*.ts.net` wildcard. Add your tunnel origin, e.g. `API_CORS_ORIGINS=https://aiden.sahiya.lk`.
- One Live session at a time.

## Tests
`pytest tests/test_live_*.py`. `tests/conftest.py` supplies dummy settings when there is no `.env`, so no setup is needed. The Live API is not called in tests.
