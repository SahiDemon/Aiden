<div align="center">

# Aiden

### Your Windows PC, a conversation away.

Talk naturally. Open your apps. Control your music. Schedule an action.<br>
Keep the conversation going from your desktop or dashboard.

![Windows](https://img.shields.io/badge/Windows-desktop-0078D4?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-dashboard-149ECA?style=flat-square&logo=react&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri_v2-desktop_app-24C8DB?style=flat-square&logo=tauri&logoColor=white)
![Rust](https://img.shields.io/badge/Rust-shell-000000?style=flat-square&logo=rust&logoColor=white)

**Voice assistant · Desktop automation · Conversations · Media · Smart home**

[Get started](#get-started) · [How it works](#how-aiden-fits-together) · [Two-pass intelligence](#the-two-pass-system) · [Documentation](#explore-further)

</div>

---

## Meet Aiden

Aiden connects natural conversation to actions on your Windows computer. Speak through your PC microphone, use a hotkey, or type in the dashboard. Aiden interprets the request, runs supported commands, and reports the result.

A local wake-word listener, an AI conversation engine, and a command executor work together behind the scenes. The native desktop app (`Aiden.exe`) wraps it all in one window with a tray icon, an animated splash, and a click-through voice overlay that shows listening and live captions without a browser.

| Say something like… | What happens |
| --- | --- |
| “Open Chrome, turn the fan off, and play my liked songs.” | One sentence becomes a validated multi-step plan. The reply starts while the actions run, and any failure is reported afterwards. |
| “Close Notepad in ten minutes.” / “Lock my PC in five.” | Delayed actions you can see in the dashboard and cancel. Timers and scheduled commands survive across turns. |
| “Pause.” / “Next song.” / “Turn it up.” | The media router checks Spotify, Jellyfin and Windows browser media sessions, controls the one actually playing, and asks if it is truly ambiguous. |
| “Play Friends on Jellyfin.” | Finds the series, then uses watch progress and episode information to pick up where you left off. |
| “Open my game.” | Searches installed apps and Steam context; asks only for the detail it is missing. |
| “Switch to headphones, dim the screen, turn Bluetooth off.” | Windows audio output, brightness, Wi-Fi, Bluetooth, airplane mode and power plans through supported system controls. |
| “How’s my CPU and GPU doing?” / “What’s running right now?” | Reads live CPU, GPU and battery status and the running process list, and answers from what it actually sees. |
| “Turn on the fan, speed three.” | Controls your ESP32 smart-home device with live state in the dashboard. |
| Press **Live** and just talk. | A real-time Gemini Live conversation: interrupt it mid-sentence, and it acts on commands while it keeps talking. |
| From your phone: “Shut down the PC.” | Safe requests run; risky ones wait for a fingerprint or face check on your phone before anything happens. |
| “Boost my PC.” / “Restore my apps.” | Game Booster closes or suspends background apps and switches the power plan, then puts everything back on request. |
| Ask a question, then a follow-up. | Keeps conversational context, listens for your answer when it asks something, and lets you interrupt. |

Behind that: a personalised on-device wake word, a two-pass AI that fetches context only when needed, streaming expressive speech with automatic fallbacks, a native Rust/Tauri desktop app with a voice overlay, a React dashboard that works from any device, and a tested command layer that will not run a power action or quit Aiden unless you actually asked for it.

Examples depend on your configured integrations, available devices, and the information in your request.

## What makes it interesting

**It can look before it acts.** The two-pass system requests relevant context, such as installed apps or running processes, when the request needs it. Simple requests can take a faster route.

**The conversation can continue.** When Aiden asks a question, it can listen for your answer and carry context into the next turn. You can interrupt output and stop an active listen.

**It has a desktop presence.** `Aiden.exe` is a small Rust (Tauri v2) shell that runs the Python backend as a sidecar, shows an animated splash while it boots, keeps a tray icon, and draws a click-through voice overlay with live captions. WebSocket updates keep the desktop app, dashboard and phone in sync.

**It keeps itself up to date.** A few seconds after start (or from the tray's **Check for Updates…**), the desktop app checks GitHub Releases. When a newer signed version exists, an animated update window shows the download, signature check, install and restart, then Aiden reopens on the new version.

**Game Booster frees your PC for gaming.** Boost closes or suspends background apps, trims memory and switches the Windows power plan; **Restore All** always ends the boost and restores the plan, even when an app cannot be put back. Apps that fail to restore are listed with the reason, with **Retry**, **Retry as admin** (one UAC prompt) and Dismiss. Core Windows, security and Aiden processes are protected and never touched.

**Actions can happen later.** Delayed commands and timers have dashboard visibility and cancellation paths. Ask now and have a supported action run after a delay.

**Playback follows what you are using.** The media router checks Spotify, Jellyfin, and Windows browser media sessions. It remembers playback temporarily paused for listening and preserves a requested pause through follow-up turns. If the choice is ambiguous, it asks rather than choosing an arbitrary player.

**Live mode is a real-time conversation.** Press **Live** in the dashboard for a Gemini Live voice session: talk naturally, interrupt at any time, and Aiden acts on commands while it keeps talking. It runs separately from the wake word, with a session time limit, idle timeout, and a daily spend cap. Risky actions (power, closing programs, shell commands) still need confirmation. [Live mode guide →](docs/live-mode.md)

**Your phone gets safe remote access.** Behind Cloudflare Access, safe requests run as usual while risky ones (power, closing programs, shell commands, quitting Aiden) wait for your approval. Add a phone passkey and approval becomes a fingerprint or face check that covers risky actions for 10 minutes. Remote requests are rate-limited and logged, and Settings → Security shows the activity. [Remote access guide →](docs/remote-access.md)

**Replies sound expressive.** Spoken replies default to streaming Gemini TTS (voice "Fola") with tone and inline expression tags, a per-key rotation and audio cache, and automatic fallback to Edge, then offline TTS. Aiden also starts speaking its planned reply before commands finish and reports failures afterwards. Pick and preview voices in **Settings → Speech**. [Speech voices →](docs/speech-voices.md)

**The voice path prepares before the cue.** CPU ONNX speech detection, microphone readiness checks, and a small background warm-up help reduce cold listening delays. They improve readiness without promising a fixed response time.

## How Aiden fits together

```mermaid
flowchart TB
    subgraph Input[Choose how to talk to Aiden]
        Voice[Wake word or hotkey]
        Web[Dashboard voice or text]
    end
    Voice --> Speech[PC speech capture and transcription]
    Web --> API[FastAPI and WebSocket bridge]
    Speech --> Core[Assistant and conversation context]
    API <--> Core
    Core <--> AI[Groq, Gemini, or Ollama]
    Core --> Execute[Command executor]
    Execute --> PC[Windows, apps, and games]
    Execute --> Media[Music and video players]
    Execute --> Home[Configured ESP32 devices]
    Execute --> Timers[Delayed actions and timers]
    Core --> Reply[Speech reply and live status]
    Reply --> UI[Desktop app, voice overlay and dashboard]
    Core <--> Data[PostgreSQL history and Redis context]
```

Requests from outside the PC pass an access check first, and risky commands among them wait for your approval before the executor runs them ([remote access](docs/remote-access.md)).

The **assistant** coordinates the conversation. The **AI provider** proposes a structured response and commands. The **executor** runs supported actions and reports their outcomes. The desktop app, voice overlay and dashboard display the result.

### The two-pass system

A vague request often needs facts from your PC. Instead of supplying every piece of system information for every question, Aiden can first ask the model what context is relevant.

1. **Pass 1 — decide what is needed.** Aiden sends the request and conversation context. The model can request specific information, such as installed apps or running processes.
2. **Pass 2 — plan with that context.** If extra information is requested, Aiden gathers it and asks for a final response and action plan.
3. **Execute and report.** Supported commands run through the executor, and the reply uses their reported outcomes.

```mermaid
flowchart TD
    Request[Your request] --> Fast{Clearly needs no extra PC context?}
    Fast -->|Yes| Direct[One direct AI request]
    Fast -->|No| First[Pass 1: decide what information is needed]
    First --> Need{Extra context requested?}
    Need -->|Yes| Gather[Gather the requested PC information]
    Gather --> Second[Pass 2: respond with that information]
    Need -->|No| Plan[Response and action plan]
    Direct --> Plan
    Second --> Plan
    Plan --> Run[Execute supported commands]
    Run --> Result[Report the result]
```

**Two-pass does not mean two model calls every time.** A local classifier can skip the context-selection pass for simple requests. A Pass 1 response that needs no extra context can also be used directly. Repair or fallback requests may add calls when a response is incomplete.

For example, opening an app may need the installed-app list; closing a vaguely named program may need running-process information. A general knowledge question usually does not need either. [Architecture guide →](docs/architecture.md)

## Get started

### Quickest: install the desktop app

Download `Aiden-Setup.exe` from the [latest release](https://github.com/SahiDemon/Aiden/releases/latest) and run it.

- It is a small (a few MB) animated setup app: the Aiden logo ignites, a progress ring follows the real download and install, and Aiden opens when it finishes. There are no wizard pages or Next buttons.
- It downloads the newest Aiden from GitHub, checks the signature, closes a running Aiden, and installs silently for your user (no admin prompt) into `%LOCALAPPDATA%\Aiden`. If Aiden is already up to date it just opens it.
- If something goes wrong (no internet, failed signature check, low disk space, failed install) it says so and offers Try again, the log, and a link to the full installer. You can cancel during the download.
- A first-run wizard asks for your API keys. Your settings, keys and models live in `%APPDATA%\Aiden`, so upgrades never touch them.

**Offline or manual install:** every release also carries the full installer, `Aiden_<version>_x64-setup.exe` (for example `Aiden_2.1.1_x64-setup.exe`). It is the same one-click, per-user install without the download step, and it is what in-app updates use.

Once installed, Aiden updates itself; you do not need to run the setup again.

### From source

Use this path to develop Aiden or run it from scripts.

### 1. Install the prerequisites

| Requirement | Purpose |
| --- | --- |
| Windows | Desktop controls, tray app, and native media integration |
| Python 3.10+ | Assistant backend; Python 3.11 is recommended by the installer |
| Node.js 22.12+ | Dashboard and desktop app builds |
| Git | Clone and update the project |
| A working microphone | PC voice input; typing also works |

Enable Python on PATH and reopen PowerShell after installing prerequisites.

### 2. Clone and install

```powershell
git clone https://github.com/SahiDemon/Aiden.git
cd Aiden
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer creates or reuses a Python environment, installs dependencies, downloads the default English Vosk model, creates `.env` if missing, and builds the dashboard. It preserves an existing `.env`.

To include development tools:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev
```

### 3. Add your service credentials

Edit your local `.env`. A minimal Groq-based setup uses:

```dotenv
LLM_PROVIDER=groq
GROQ_API_KEY=your-key
NEON_DATABASE_URL=your-postgresql-connection-string
REDIS_URL=your-redis-connection-string
```

The current configuration requires a configured LLM provider, PostgreSQL, and Redis. Groq is also used for PC speech transcription, including when another LLM provider is selected. [Provider and integration setup →](docs/configuration.md)

### 4. Launch and try it

```powershell
.\run_aiden.ps1 -Debug
```

Open **[localhost:5000](http://localhost:5000)** and try “What time is it?” or “Open Notepad.” Once setup works, launch with `.\run_aiden.ps1` for the background tray experience.

| Default control | Action |
| --- | --- |
| `Ctrl+Shift+Space` | Activate PC voice input |
| `Ctrl+.` | Toggle wake-word listening |
| `Ctrl+Shift+/` | Stop an active listen |
| Tray menu | Manage the running app |

Hotkeys can be changed in `.env`. Wake phrases depend on the selected engine and model; a custom openWakeWord “Aiden” model must be supplied separately. [Full setup guide →](docs/setup.md)

## Choose your integrations

| Integration | What it adds | Setup |
| --- | --- | --- |
| Groq / Gemini / Ollama | Cloud or local LLM responses | [Configuration](docs/configuration.md) |
| Vosk / Porcupine / openWakeWord | Local wake-word detection | [Microphone and activation](docs/configuration.md#microphone-and-activation) |
| Gemini TTS / Edge / Google / local TTS | Spoken replies (Gemini is the default, with Edge and offline fallback) | [Speech voices](docs/speech-voices.md), [Configuration](docs/configuration.md), [Google voices](docs/guides/google-chirp-tts.md) |
| Gemini Live | Real-time voice conversations from the dashboard | [Live mode](docs/live-mode.md) |
| Receptionist (experimental) | Opt-in, separate-process call-handling prototype with English/Sinhala prompts; phone integration is unproven | [Receptionist](docs/receptionist.md), [call flow](docs/receptionist-call-flow.md) |
| Spotify | Music search and playback control | `SPOTIFY_*` credentials |
| Jellyfin | Movie and series playback on connected sessions | `JELLYFIN_URL` and `JELLYFIN_API_KEY` |
| Chromium media sessions | Current browser playback controls on Windows | Installed Windows media dependencies and a browser that publishes media sessions |
| ESP32 | Smart-home controls and device state | Enable and configure your own device |
| UPS monitoring | Optional power alerts and shutdown behavior | [UPS guide](docs/guides/ups-monitoring.md) |
| Cloudflare Tunnel | Optional access from another device, gated by a Cloudflare Access JWT or `API_AUTH_TOKEN`; risky commands also need your approval | [Security and remote access](SECURITY.md) |
| Phone passkey | Approve risky remote commands with a fingerprint or face check | `API_WEBAUTHN_RP_ID`, then Settings → Security ([guide](docs/remote-access.md)) |

### What stays local—and what needs the network

Wake-word detection, microphone capture, speech activity detection, and Windows actions run on your PC. PC command audio is sent to Groq for transcription. Cloud LLMs and cloud speech services require internet access; Ollama can provide local LLM responses. Dashboard device-microphone input uses the browser's speech-recognition support. Live mode streams your microphone audio from the browser through the local backend to Gemini, and only starts when you press **Go live**. The receptionist prototype is a separate opt-in process and does not upload call audio.

Credentials belong in `.env`, never in Git. The backend normally listens on localhost and does not provide its own authenticated-user boundary. Configure access protection before publishing it remotely. [Data flow and security →](SECURITY.md)

Anything that reaches the API from outside the PC counts as remote: safe requests run, and risky ones wait for your approval (a Confirm tap, or a phone passkey check once you add one). Remote requests are rate-limited and written to `logs/remote_audit.jsonl`. Full setup and settings: [Remote access guide](docs/remote-access.md).

<details>
<summary><strong>Project map and development commands</strong></summary>

```text
Aiden/
├── src/                 Assistant, speech, AI, actions, API, media, and tray
├── dashboard/           React dashboard
├── desktop/             Tauri v2 (Rust) desktop app: splash, voice overlay, tray, updater
│   └── setup/           Animated Aiden-Setup.exe (small web setup app)
├── config/              Shared prompts and configuration assets
├── packaging/           Backend executable definitions
├── tests/               Backend regression tests
├── .github/workflows/   CI: backend and dashboard tests, dashboard build
├── scripts/             Release builds, Windows helpers, and diagnostics
├── tools/               Optional local Windows helpers
└── docs/                Setup, architecture, and integration guides
```

```powershell
# Backend, including regression tests beside their modules
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest

# Dashboard
cd dashboard
npm ci
npm run dev
npm run test -- --watchAll=false
npm run build
```

If setup reused `venv`, substitute it for `.venv`. For a repeatable install, add `-c constraints.txt` to the `pip install` line to use the versions this project was last verified with. GitHub Actions runs the backend and dashboard tests on every pull request. To see where speech latency goes, run `python scripts/diagnostics/latency_report.py --since <date>` ([guide](docs/voice-latency.md)).

Everyday `install.ps1`, `run_aiden.ps1`, and `stop_aiden.ps1` stay at the root. Build and maintenance tools are grouped in the [script directory](scripts/README.md); the [release guide](scripts/release/README.md) covers the desktop installer build.

**Building the installers.** Releases are built by GitHub Actions when a version tag is pushed (see the [release guide](scripts/release/README.md)). Locally, `scripts/release/build_desktop.ps1` builds the desktop app installer and fails if any secret or personal file is in the bundle. Use `--release` for Rust; a debug `cargo build` creates a multi-gigabyte `target/debug` folder. The build scripts keep temp files and the npm, pip and PyInstaller caches off the system drive: they go to `build-cache` at the root of the repo's drive (for example `F:\build-cache`), or to `AIDEN_BUILD_ROOT` when set.

Environments, model binaries, logs, caches, and generated builds stay local. Some opt-in diagnostics can change playback or Windows state; keep them separate from automated tests. [Contribution guide →](CONTRIBUTING.md)

</details>

## Explore further

| Guide | Start here when… |
| --- | --- |
| [Documentation index](docs/README.md) | You want the full map. |
| [Setup](docs/setup.md) | You are installing or updating Aiden. |
| [Configuration](docs/configuration.md) | You want another provider, microphone, or integration. |
| [Architecture](docs/architecture.md) | You want to understand the system and request lifecycle. |
| [Troubleshooting](docs/troubleshooting.md) | Something is not working as expected. |
| [Voice latency](docs/voice-latency.md) | You are investigating response timing. |
| [Live mode](docs/live-mode.md) | You want real-time Gemini Live voice conversations. |
| [Speech voices](docs/speech-voices.md) | You want to change or add spoken-reply voices. |
| [Receptionist](docs/receptionist.md) | You are exploring the experimental call-handling prototype. |
| [Agent setup](docs/agent-setup.md) | You are an AI coding agent (or want the shortest verified setup path). |
| [Remote access](docs/remote-access.md) | You want to use Aiden from your phone with passkey approval. |
| [Security](SECURITY.md) | You are configuring credentials or remote access. |
| [Changelog](docs/CHANGELOG.md) | You want the project history. |

---

<div align="center">

**Built around your Windows desktop, connected through conversation.**

`voice-assistant` · `gemini-live` · `windows-automation` · `two-pass-ai` · `react-dashboard` · `tauri` · `rust` · `smart-home`

</div>
