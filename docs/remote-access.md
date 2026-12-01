# Use Aiden from your phone

This guide sets up safe access from another device: a login in front of Aiden, then a fingerprint or face check before risky commands run.

## How the protection fits together

1. **Login (Cloudflare Access).** Anyone who reaches your public address must sign in first. Allow only your own email, and use an identity provider that supports passkeys, such as GitHub or Google.
2. **Backend check.** Aiden verifies the Access token on every request and WebSocket, so the login page cannot be bypassed through another route. Remote callers are rate-limited per address.
3. **Approval of risky commands.** Safe requests (open an app, volume, chat) run straight away. Power actions, closing programs, shell commands and quitting Aiden wait for your approval on screen.
4. **Phone passkey (optional, recommended).** Approval becomes a fingerprint or face check. One good check covers risky actions from that browser for 10 minutes.

Direct use on the PC itself (`http://localhost:5000`) is never limited and needs no approval.

## 1. Publish Aiden behind Cloudflare Access

1. Run a Cloudflare Tunnel to `http://localhost:5000` and add an Access application for your hostname, for example `aiden.example.com`.
2. Add an identity provider under Zero Trust → Settings → Authentication. For GitHub, create an OAuth app with the callback URL `https://<your-team>.cloudflareaccess.com/cdn-cgi/access/callback` and paste its client ID and secret into Cloudflare. Register a passkey on that GitHub or Google account.
3. In the application's policy, allow only your email, and in the application settings allow only that identity provider. Choose a session length you are comfortable with; a longer session means fewer logins but a stolen session stays useful longer.
4. Put the team domain and the application's AUD tag in `.env`, then restart Aiden:

```text
API_CF_ACCESS_TEAM_DOMAIN=<your-team>.cloudflareaccess.com
API_CF_ACCESS_AUD=<application AUD tag>
```

`API_AUTH_TOKEN` is an alternative shared token for scripts. Remote traffic with neither a valid Access token nor the shared token is rejected.

## 2. Add your phone passkey

1. In `.env`, set `API_WEBAUTHN_RP_ID` to your public hostname (for example `aiden.example.com`) and restart Aiden.
2. On the PC, open `http://localhost:5000` → **Settings → Security** → **Make pairing code**. The 8-digit code works once and expires in 5 minutes. Only the PC can make one, so a stolen login cannot add a passkey.
3. On your phone, open your public address → **Settings → Security**, enter the code and tap **Set up passkey**. Approve with your fingerprint or face.

Passkeys only work on the hostname set in `API_WEBAUTHN_RP_ID`. Remove a passkey from Settings → Security on the PC.

## 3. Approving risky commands

Ask for something risky, for example "close Notepad". Aiden replies that it needs your OK and shows a card. With a passkey, tap **Verify with fingerprint or face**; without one, tap **Confirm**. Cancel works immediately. Each request lasts 2 minutes and works once, and Aiden runs exactly what the card shows.

After a passkey check, further risky commands from that browser run without a prompt until the window ends (default 10 minutes). **End approval now** in Settings → Security closes it early.

## Activity and audit log

Remote requests are written to `logs/remote_audit.jsonl`: blocked requests, remote messages, held, approved and cancelled commands, passkey changes. Message text is shortened and credentials are never recorded. On the PC, Settings → Security shows the recent activity, how many approval windows are open, and a **Clear** button.

Remote rate limits per address: messages 30/min, approvals 30/min, passkey routes 20/min, everything else 600/min.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `API_CF_ACCESS_TEAM_DOMAIN` | empty | Your Cloudflare Access team domain |
| `API_CF_ACCESS_AUD` | empty | The Access application's AUD tag |
| `API_AUTH_TOKEN` | empty | Optional shared token for non-browser callers |
| `API_CORS_ORIGINS` | empty | Extra browser origins, for example your public address |
| `API_REMOTE_CONFIRM_DANGEROUS` | `true` | Ask for approval before risky remote commands |
| `API_WEBAUTHN_RP_ID` | empty | Public hostname passkeys are tied to |
| `API_WEBAUTHN_ORIGINS` | `https://<rp id>` | Comma-separated allowed origins for passkeys |
| `API_APPROVAL_GRANT_MINUTES` | `10` | How long one passkey check covers risky commands |

## What this does not protect against

Approval guards against a mistaken or prompt-injected AI action and a borrowed, unlocked phone. It cannot stop someone who controls the PC itself, and anyone holding both your login and your unlocked phone passkey. Keep devices locked and see [SECURITY.md](../SECURITY.md).
