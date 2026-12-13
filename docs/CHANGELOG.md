# Changelog

## 2.2.4

- Answers asked for together with actions (CPU, RAM, GPU, UPS) are spoken again; RAM usage is a command; GPU status reads decimal values.
- A sentence with a question and an "open" request is no longer planned as the question alone.
- The API reports the real version.

- Speaking again while commands are running no longer drops the rest of them. A shutdown or restart that has not happened yet is still cancelled, and the Stop hotkey cancels everything.
- Several commands run in the order spoken. Anything that ends the session (shutdown, restart, sleep, lock, closing Aiden, a power timer under two minutes) runs last; output switching and volume are placed around playback so they take effect.
- One failing command no longer stops the ones after it.
- Aiden now sees which apps are open and what happened to recent commands, including interrupted ones, before it plans; it answers "why didn't it play?" from that and does not repeat work still in progress.
- When Spotify has to be opened first, Aiden says so instead of claiming it is already playing, and reports the result. Anything that fails after you interrupt is spoken without being asked.
- A plan that leaves out something you asked for (play, volume, shutdown, fan) is corrected before anything runs, and a correction can never remove a command.
- Spotify liked songs: sign-in now asks for library access, and signs in again once if it is missing.
- A key or token in `.env` is no longer replaced by an older copy saved with the dashboard settings.

**Scheduled actions**
- A scheduled request with several steps ("in 5 minutes play Spotify on my speakers at 100%, turn the fan off and lock") now keeps every step and runs them in order, with the same rules as spoken commands: output switch before play, volume after it, and anything that ends the session last. Before, only the play step was kept. Older single-step timers still load and run.
- One step failing does not stop the others. When a schedule fires, Aiden says what it is doing ("Playing Spotify at 100% now, as scheduled") and then whether it worked, naming any step that failed. It waits while you are speaking, and a shutdown, restart, sleep or lock is announced and spoken before it runs.
- Changing a schedule ("not 5 minutes, 30 seconds") moves or replaces the existing one instead of adding a second. "Also in 10 minutes…" still adds a new one.
- A timer that came due while Aiden was off is marked as missed and not run late.
- "Play … at 100%" now sets the volume, and "on my speakers" switches the audio output instead of picking a Spotify device.
- Spotify is no longer resumed after you closed it, which caused a "Device not found" error.
- A request with missing details gets a specific question ("When should I do that?", "What should I play?") instead of a generic one.
- Remote confirmation now checks every step inside a scheduled action, including older command shapes, and holds a schedule it cannot read. Clearing the Recycle Bin is held too.
- Dashboard: the scheduled-actions panel and a new card in the conversation show each step in plain words, a live countdown, the due time, the status (waiting, running, done, failed, cancelled, missed) with per-step results, and a Cancel button. Cards saved in chat history show the outcome after a reload. Ordinary actions show as short readable labels instead of raw command text.

## 2.2.3 — 2026-12-12

**Fixes**
- With Admin mode on, a Spotify sign-in (or any link Aiden opens) no longer opens a Documents folder window instead of your browser. Aiden now starts the browser's address handler as your normal user.
- The Cloudflare Tunnel starts again. A blank value saved in the dashboard settings could override the tunnel token in `.env`; a saved blank no longer erases a value set in `.env`.

**Settings**
- New "Use multiple Gemini keys" switch (Settings, AI). Off shows and uses a single Gemini key; on keeps the extra keys and rotation. It is on by default, so current setups keep working.

## 2.2.2 — 2026-12-11

**Startup**
- The startup entrance now plays together with the startup music and the spoken greeting. The launch splash fades out as the greeting begins, the entrance hands over to the speaking glow, and the main window opens when the greeting ends. The entrance can no longer be replaced by the talking animation when the greeting's speech arrives first.
- The splash and update-window glow no longer show a hard rectangular edge over busy wallpapers, and the Phoenix splash moves exactly like Blue (the spinning ember oval is gone).

**Themes**
- Two themes, Blue (default) and Phoenix (warm fire), colour the overlay, splash, update window, setup app and dashboard together, and the logo mark follows the theme. Both are now darker, and a new Surface setting adds AMOLED black (pure black surfaces; only the accent colour changes) that works with either theme. Warm studio and Midnight blue are gone; people on Warm studio move to Phoenix, everyone else to Blue. The tray and app icons stay blue.

**Voice**
- "Open <name>" now opens the installed app first and only uses a website for well-known web services, so "open Jellyfin" opens Jellyfin and "open YouTube and Jellyfin" does both. Unknown names ask instead of opening a download page.
- Aiden no longer mutes its own audio while listening, and clears a mute left behind by an earlier run.

**Caching**
- Spoken audio is cached on disk in front of Redis, so the welcome voice and repeated lines play at once, and Aiden generates the other greetings in the background a few per launch. Repeated lines now get a stable cache key.
- The installed-apps list is now really stored in Redis (it was silently never saved).
- Redis dropping or being unreachable no longer stalls Aiden or stops it starting: it switches to a local cache straight away and returns to Redis when it answers again.

**Dashboard**
- The Live page orb no longer shows box edges or heavy halo clutter.
- The Game Booster page is shorter: the list of apps that were not running is gone, and the summary card only appears when something needs attention.

## 2.2.1 — 2026-12-11

**Faster downloads**
- Releases are now also hosted on Cloudflare R2. The in-app updater and the setup app read the fast mirror first and fall back to GitHub automatically if it is unavailable. Every download is still checked against the signature before it is installed.

## 2.2.0 — 2026-12-11

**New startup and voice animation**
- The voice overlay has a new fluid edge glow: soft light that flows in from the screen edges with no visible frame, a bright swell that travels around the screen and settles into a calm breathing aura. It changes colour for listening, thinking and speaking.
- Aiden plays a short cinematic entrance once each time it starts: the screen dims, the glow arrives, the Aiden logo blurs in with light wisps and embers, then it fades out. Turn it off in Settings with **Startup animation**.
- The voice capsule now drops in with a blur instead of zooming, and fades out before it hides.

**Game Booster**
- New **Clean memory** button, and Boost now cleans memory too: it empties background apps' working sets, the file cache, modified and standby lists, and combines memory. It never touches the app in front, watched games, anti-cheat, Aiden or Windows core processes, and it shows the real before and after numbers.
- Profiles can be edited: name, description, power plan and per-app rules. The built-in profiles can be reset to default.
- After a boost Aiden tells you what it changed, what it couldn't touch, and which profile apps weren't running, with an **Apply changes** button when your rules differ from what was applied.

**Voice**
- "Please boost my PC", "speed up my computer", "free up RAM" and similar phrasings now work, while negated or chained requests still go to the full assistant. Aiden says a short acknowledgement and then what actually happened.

**Administrator mode**
- Optional **Admin mode** starts Aiden elevated through scheduled tasks with a single UAC prompt, so memory cleaning works without asking each time. Apps Aiden opens still run as you. Use `run_aiden.ps1 -Elevated` in development.

## 2.1.1 — 2026-12-10

**New setup app**
- `Aiden-Setup.exe` is now a small animated setup app (a few MB) instead of the plain installer window. The Aiden logo ignites, a progress ring follows the real download and install, and it folds into the logo with a bloom before Aiden opens. No wizard pages and no admin prompt.
- It downloads the newest Aiden from GitHub, checks the signature, closes a running Aiden, installs for your user and opens it. If Aiden is already up to date it just opens it.
- Clear screens for no internet, a failed signature check, low disk space and a failed install, with Try again, the log, and a link to the full installer. You can cancel during the download.
- The full offline installer is still on every release as `Aiden_<version>_x64-setup.exe`. In-app updates use it, unchanged.

## 2.1.0 — 2026-12-10

**Updates and install**
- Aiden updates itself. A few seconds after start (or from the tray's **Check for Updates…**), it checks GitHub Releases. When a new version is out, an animated update window shows the download, signature check, install and restart, then Aiden reopens on the new version.
- One-click installer: run `Aiden-Setup.exe` and it installs straight away. There are no wizard pages or Next buttons. It shows one branded progress window and opens Aiden when it's done.
- Updates are signed, and the app refuses an installer whose signature doesn't match.
- Releases are built and published by GitHub Actions when a version tag is pushed.

**Game Booster**
- Restore All always ends boost and restores the power plan, even when an app can't be put back. Apps a service already reopened count as restored and are never launched twice.
- Apps that fail to restore are listed with the reason, plus Retry, **Retry as admin** (one UAC prompt) and Dismiss.

## 2.0.0 — 2026-12-10

Aiden is now a native Windows desktop app. Download `Aiden-Setup.exe`, run it, and it installs per user with no admin prompt.

**Desktop app**
- `Aiden.exe` is a small Rust (Tauri v2) shell that runs the Python backend as a sidecar inside a Windows Job Object, so the backend never outlives the app.
- An animated transparent splash shows live boot stages and finishes with the startup greeting.
- A click-through voice overlay shows the listening aura and word-by-word captions while Aiden speaks.
- Native tray menu (open, activate voice, toggle wake word, boost/restore, restart engine, quit), single-instance focus, custom titlebar, and an **Application** settings tab: tray behaviour, splash, overlay, start sound, launch at startup, always on top.
- "Launch at Windows startup" also clears a stale Task Manager "Disabled" entry that used to block autostart silently.
- First-run wizard for API keys. User data (`.env`, passkeys, booster config, models, logs) lives in `%APPDATA%\Aiden`, apart from the install folder, so upgrades never touch it. `scripts/windows/setup_owner_desktop.ps1` moves an existing source install's data there.
- `scripts/release/build_desktop.ps1` builds the installer and fails if any secret, personal config or model file is in the bundle.

**Faster replies**
- A local fast path handles unambiguous single commands (open notepad, boost my PC, volume, brightness, Wi-Fi/Bluetooth, fan, lock) in under a millisecond with no LLM call.
- Command history is saved to the database in the background. Each command used to wait 2–4 s on that write.
- Conversation summaries apply instantly and are refined by the LLM in the background.
- The backend binds its port before slow service setup, and listening starts as soon as local app audio is muted. Browser media state waits at most 0.25 s, down from 1 s.

**Fixes**
- Gemini 3.8 TTS no longer reads the voice style aloud. Style is sent as `speechMetadata.style`, filler tags are dropped, and pause tags become punctuation.
- "Open Marvel Rivals" (or any installed game) launches the game instead of searching Google.
- Spotify is unmuted before playback so music never resumes silently, and a quick Spotify sign-in cuts off the stale "opening the browser" line.
- Booster cards no longer overflow when the devices panel is open. The New conversation button stays on one line.

**Removed**
- The Electron overlay (`overlay/`) and its installer scripts, replaced by the desktop app. Running from source with `run_aiden.ps1` still works.

**Measured footprint** (installed app, 90 minutes after start, dashboard window open, 12-core PC, 20 s sample)
- `Aiden.exe` (Rust shell): about 13 MB RAM, 0% CPU.
- Python backend at idle: under 1% CPU, about 90 MB working set.
- Whole app including the WebView2 dashboard: about 4% CPU, about 430 MB working set.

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
