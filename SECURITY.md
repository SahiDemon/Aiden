# Security and privacy

Aiden can launch/close programs, control media, issue Windows actions, and execute shell commands with your user’s permissions. Treat access to its backend as access to those capabilities.

## Local and remote access

Keep `API_HOST=localhost`, the shipped default. The backend does not independently authenticate its command/API callers. Local software running as your user can reach the local API. Do not publish it through port forwarding or a tunnel without an authentication boundary.

For Cloudflare Tunnel, configure a Cloudflare Access application that allows only intended identities, allow only identities that sign in with a passkey (for example GitHub or Google with a passkey on that account), avoid broad bypass policies, and enable Access token validation at the tunnel/origin. Verify anonymous requests are rejected for REST and WebSocket endpoints. A login screen alone does not prove alternate routes are protected.

**Dangerous commands from remote devices need your approval.** Anything that reaches the API other than directly over loopback (Cloudflare Tunnel, Tailscale, shared token) counts as remote. Safe commands run straight away, but power actions, closing programs, shell commands and quitting Aiden are held until you approve them on screen. Approval takes 2 minutes at most, works once, and runs exactly what was shown. Live mode has its own confirmation.

With a phone passkey set up (Settings → Security), approving means a fingerprint or face check (WebAuthn with user verification). A good check opens an approval window (`API_APPROVAL_GRANT_MINUTES`, default 10) for that browser only: it is an HttpOnly, SameSite=Strict cookie holding a random token, and the PC stores only its hash. Passkeys can only be added by someone at the PC, who makes a one-time 8-digit pairing code (5 minutes, 5 guesses), so a stolen Cloudflare login cannot enrol a new passkey. Without a passkey, approving is a plain Confirm tap. Set `API_REMOTE_CONFIRM_DANGEROUS=false` to turn the prompts off. This guards against a mistaken or prompt-injected model and a borrowed unlocked phone; it cannot stop someone who controls the PC itself.

**Remote activity is rate-limited and logged.** Remote callers are limited per address (messages 30/min, approvals 30/min, passkey routes 20/min, everything else 600/min); direct local use is never limited. `logs/remote_audit.jsonl` records blocked requests, remote messages, held, approved and cancelled commands and passkey changes. It keeps message text short and never records credentials.

Cloudflare account MFA protects the administrative account; Access login protects the published application and is separate. Sessions here last 30 days: that cuts repeat logins but means a stolen session stays useful longer, so the passkey approval above is what guards risky actions. Keep devices locked and revoke sessions when a device or account is compromised.

## Credentials and release output

- Store secrets only in local `.env` or appropriate environment variables; commit placeholders in `.env.example`.
- Do not commit tunnel tokens, service-account JSON, personal wake models, transcripts, or diagnostic recordings.
- `scripts/release/build_desktop.ps1` audits the staged desktop bundle and fails on any `.env`, API key pattern, passkey or personal config file, or wake-word model before packaging the installer.
- `scripts/release/build_exe.ps1` is intended for a personal executable and can copy the local `.env`; do not redistribute it without sanitizing configuration.
- Review `dist/Aiden`, the staged desktop sidecar, and optional tools before publishing artifacts. Ignoring files in Git does not automatically exclude them from packaging.

## Data flow

Wake-word recognition is local. Recorded voice commands are sent to Groq for transcription. Selected cloud LLM providers receive conversation/context data, which can include application and process information. Edge TTS and Google TTS use network services. Ollama moves LLM inference to your configured endpoint, but does not replace Groq voice transcription or the configured database/cache.

PostgreSQL and Redis store application data. Logs and explicitly enabled diagnostics may contain private text or audio. Redact logs before sharing, configure retention appropriate to your use, and back up credentials securely outside the repository.

## Report an issue

Report security issues privately to the repository owner through your established contact channel. Provide the affected version and reproduction steps without publishing credentials or an exploit against a live installation. Rotate exposed credentials promptly; deleting a committed file does not remove it from Git history.
