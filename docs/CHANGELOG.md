# Changelog

## Unreleased — 2026-12-02

- Remote requests (Cloudflare Tunnel, Tailscale, token) can still run safe commands, but power actions, closing programs, shell commands and quitting Aiden now wait for approval on screen. With a phone passkey set up in Settings → Security, approval is a fingerprint or face check and one approval covers dangerous commands for 10 minutes. Passkeys can only be added from the PC with a one-time code. New settings: `API_REMOTE_CONFIRM_DANGEROUS`, `API_WEBAUTHN_RP_ID`, `API_WEBAUTHN_ORIGINS`, `API_APPROVAL_GRANT_MINUTES`.
- Remote callers are rate-limited, and `logs/remote_audit.jsonl` records blocked requests, remote messages and approvals. Settings → Security shows recent remote activity and can clear it.
- Added `scripts/diagnostics/latency_report.py` for per-stage latency figures, a GitHub Actions workflow (backend and dashboard tests, dashboard build) and `constraints.txt` for repeatable installs.
- Moved the assistant's helper functions into `src/core/assistant_helpers.py` with no behaviour change. Updated `SECURITY.md` for the new login and approval model.

## Unreleased — 2026-11-20

- Switched spoken replies to Gemini TTS (`gemini-3.8-flash-lite-tts`, voice "Fola") with streaming playback (~0.8–1.0 s to first audio), per-key rotation, an audio cache, and automatic fallback to Edge then offline TTS. New `SPEECH_GEMINI_TTS_*` settings (also editable in dashboard Settings → Speech). Style direction is a leading `[tone]` bracket only.
- Replies now carry expression: the brain emits a `tone` and inline tags (`<breath>`, `<short pause>`, …); `src/speech/expression.py` validates tags/tone and fills gaps in code. Tags are stripped from the dashboard, chat history and logs.
- Aiden now speaks the planned reply before commands finish and reports failures afterwards; power actions and result-dependent answers still wait. Forced UPS/idle shutdowns wait only briefly for the goodbye line.
- Rewrote the startup greeting and other code-spoken lines into short, understated, time-of-day-aware phrases.
- Brain model unchanged (`gemini-2.5-flash-lite`): a 30-command comparison against 3.1/3.5 flash-lite, 3.6/3.8 flash and Gemini 4 found no better speed/accuracy trade-off.

## Unreleased — 2026-10-25

- Added an owner-operated Windows Bluetooth call-audio proof app: explicit phone endpoints, local level measurement, cached Sinhala/English output, no cloud upload or recording, and a separate live-call validation procedure.
- Documented the S26 → domestic forwarding → A53 → PC/ESP32 → restricted cloud receptionist architecture, distinguishing implemented tests from unproven phone/cloud integration.

- Made Sinhala the receptionist's default introduction language, retaining English switching and an explicit English option.
- Added an official-source comparison of Google, Azure and ElevenLabs Sinhala speech support, trial boundaries and a native-speaker evaluation plan. No cloud audio evaluation or billing changes were made.

## Unreleased — 2026-10-24

- Added an opt-in, separate-process Aiden receptionist simulation with English/Sinhala prompts, consent-based local summaries/transcripts and optional caller audio, bounded local alerts, retention/deletion, and a read-only Android/audio bridge diagnostic.
- Left the normal assistant, dashboard, API, configuration and phone settings unchanged. Documented phone integration gates, audio isolation requirements and current bilingual limitations in `docs/receptionist.md`.

## Unreleased — 2026-10-04

### Consolidated

- Preserved outstanding branch and worktree changes in main, including microphone readiness/recovery, delayed actions, timer presentation, smart-home controls, and Jellyfin title playback.
- Added independent Jellyfin session recovery and retained runtime prompt overrides while caching prompt defaults.
- Reused normalized Steam manifest fields when matching installed games.

### Improved

- Made the dashboard's System Status shortcut open its panel and labeled the panel toggle for accessibility.
- Replaced outdated onboarding with Windows setup, configuration, architecture, troubleshooting, contribution, and security guides.
- Made setup build the dashboard, reuse the launcher's environment selection, preserve existing configuration, and fail clearly on installation errors.
- Added setup prerequisite checks, developer dependencies, and an optional overlay build without installer packaging.
- Defaulted the API to localhost and left machine-specific optional integrations disabled for new installations.
- Prevented the coordinated release workflow from bundling private configuration, including reused backend output.

### Tidied

- Moved manual, side-effecting diagnostics outside automated test collection; retained regression tests.
- Removed generated Electron output, downloaded Vosk models, optional vendor executables, and machine-specific vendor settings from Git tracking while preserving local files.
- Moved legacy third-party Lego license and changelog files under `tools/licenses` with their attribution intact.

Earlier Aiden changes remain available in Git history. The former root changelog described the third-party Lego tool, not Aiden, and is retained separately.
