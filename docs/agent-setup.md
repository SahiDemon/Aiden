# Agent setup guide

For AI coding agents (Claude Code, Codex and similar) and for people who want the shortest reliable path to a working checkout. It covers what you can do alone, what needs the owner, how to verify each step, and the traps that have already cost time.

## What you can and cannot do alone

| You can do alone | Needs the owner (never invent or guess) |
| --- | --- |
| Clone, create the Python environment, install dependencies, build the dashboard | API keys: `GROQ_API_KEY`, `GEMINI_API_KEY`, `NEON_DATABASE_URL`, `REDIS_URL` |
| Run the backend and dashboard tests | A microphone, speakers and any ESP32, UPS, Spotify or Jellyfin hardware |
| Start, stop and restart Aiden, read its logs | Cloudflare account steps, GitHub or Google sign-in and OAuth secrets |
| Edit code, docs and tests; open pull requests | Passkey enrolment (a fingerprint or face check on the owner's phone) |

Never print, commit or paste secrets. `.env`, `config/passkeys.json` and `logs/` are git-ignored and must stay that way.

## 1. Prerequisites

Windows, Python 3.10+ (CI uses 3.13), Node.js 22.12+, Git. Use PowerShell; Aiden controls Windows, so there is no Linux or macOS path for the backend.

Check without changing anything:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly
```

## 2. Install

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev
```

This creates the Python environment, installs `requirements.txt` plus the dev tools, downloads the Vosk model, creates `.env` from `.env.example` if missing and builds the dashboard. Add `-IncludeOverlay` for the Electron overlay. For exactly the versions the project was last verified with, afterwards run `.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt`.

### The two-environment trap

`run_aiden.ps1` prefers `.venv` and falls back to `venv`. If both exist, packages installed into one are invisible to the other. Aiden once ran from `.venv` while new dependencies went into `venv`, and the new endpoints returned 500 until the right one was updated. Before installing anything, check which interpreter actually runs:

```powershell
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable)"
```

Install and test with that same interpreter (`.\.venv\Scripts\python.exe -m pip ...`), not whatever `python` is first on PATH.

## 3. Configure

Edit `.env` (never `.env.example`). The minimum is a Groq key, PostgreSQL and Redis:

```dotenv
LLM_PROVIDER=groq
GROQ_API_KEY=...
NEON_DATABASE_URL=...
REDIS_URL=...
```

Ask the owner for these. Tests do not need them: `tests/conftest.py` supplies placeholders when no `.env` exists. Every new setting must be added to `.env.example` and `src/utils/config.py` together. See [configuration](configuration.md) for providers and integrations.

## 4. Verify the checkout

Run these before and after any change; CI runs the same ones.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
cd dashboard
npm ci
npm test -- --watchAll=false
npm run build
```

Expected: every backend and dashboard test passes and the build compiles. Notes:

- Tests are hermetic: no microphone, speakers, network, database or real audio device is needed. If a new test needs one, fake it rather than skipping it, because CI has none.
- `google-genai` and `openwakeword` must be installed or a few Live-mode and wake-word tests fail on import.
- Git may warn that line endings will change from LF to CRLF. That is harmless.

## 5. Run, restart and check

```powershell
.\run_aiden.ps1 -Debug     # console visible, auto-restart active
.\run_aiden.ps1            # hidden background daemon with the tray icon
.\stop_aiden.ps1
```

A guardian process restarts the backend when it dies, so stop the guardian first or the backend comes straight back. After stopping, confirm nothing still listens on port 5000:

```powershell
Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
```

Then check the app is up, and read recent errors:

```powershell
Invoke-RestMethod http://localhost:5000/api/v1/health
Select-String -Path logs\aiden.log -Pattern "Traceback|ERROR" | Select-Object -Last 5
```

Rules of thumb:

- Python changes need a restart. Dashboard changes need `npm run build` (the backend serves `dashboard/build`) and a browser refresh.
- A health result of `degraded` usually means an optional service (ESP32, Redis) is off, not that the backend is broken.
- Some `ERROR` lines are expected on a machine without audio or with exhausted API quota (for example Gemini 429 retries). Compare with a run before your change.

## 6. Remote access and passkeys

The owner-only steps are in the [remote access guide](remote-access.md). Short version for agents:

- Set `API_WEBAUTHN_RP_ID` (a public hostname) in `.env`, restart, then ask the owner to make a pairing code on the PC and enter it on their phone. You cannot do the fingerprint step.
- Dangerous remote commands (power, kill, shell, quit) are held until approved. When testing, use harmless ones such as closing Notepad, and never test shutdown or restart.
- `logs/remote_audit.jsonl` shows what was blocked, held and approved.

## 7. Making a change

1. Work on a branch, not `main`.
2. Match the existing style: Python 3.10+, type hints at boundaries, `src.utils.logger.get_logger`, React function components. Comments explain why, not what.
3. Add tests next to the behaviour you change, then run section 4 completely.
4. Commit in small, single-purpose commits with Conventional Commit messages (`feat:`, `fix:`, `docs:`, `chore:`).
5. Open a pull request using the template: what changed, what you ran, what you could not verify.

## Done means

- Backend and dashboard tests pass and the dashboard builds.
- Aiden restarts and `/api/v1/health` answers; the log shows no new `Traceback`.
- No secrets, logs or generated files are in the diff.
- You say plainly what you could not verify (real microphone, phone, hardware).

## Quick troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| New endpoint returns 500 or a feature is missing after install | Dependency installed into the other environment; see the two-environment trap |
| `ModuleNotFoundError: webauthn`, `google.genai` or `openwakeword` | Install `requirements.txt` into the interpreter that runs Aiden |
| Port 5000 still busy after stopping | The guardian restarted the backend; stop the guardian, then confirm with `Get-NetTCPConnection` |
| `npm ci` fails with lock file out of sync | Run `npm install --package-lock-only` in `dashboard/` and commit the lock file |
| `pip` cannot resolve `torch==...+cpu` | Local builds are not on PyPI; leave torch unpinned |
| Test fails only in CI with an audio error | The test touched a real audio device; fake the mixer |
