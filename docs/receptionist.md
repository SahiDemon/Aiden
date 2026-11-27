# Aiden receptionist: prototype and feasibility

This is an opt-in mode in the existing Aiden project, launched in a separate process to restrict its capabilities. It is not attached to the normal assistant's chat, tools, memory, microphone listener, REST API or database. The Dialog primary number stays unchanged. No SIM settings, forwarding, subscriptions, purchases, call answering, contacts or call logs were changed/read during development.

**Product priority clarified on 2026-10-25: Sinhala is the primary language; English is secondary.** New sessions now start with the Sinhala introduction. Good real Sinhala speech is a release requirement, and cloud/premium providers may be evaluated rather than limiting the project to the failed local Whisper models. This does not authorize purchases, billing changes or private audio uploads. See [the provider evaluation shortlist](receptionist-sinhala-providers.md).

The later connected spare-phone inspection identified an **A53, SM-A536E**, not an A56. See [the read-only device findings](receptionist-android-a53-inspection.md). Static call-audio declarations were found, but active two-way audio and app access remain unproven.

## Feasibility conclusion

Local message intake is practical now. Automatic handling of real cellular calls is **not yet proven** on this hardware. ADB controls/debugs Android; it is not a two-way telephone audio interface. A successful `adb devices` listing proves authorization for debugging, not call audio access. The screenshot of wireless debugging is consistent with this distinction.

Read-only checks on 2026-10-24 established:

- One authorized ADB connection; Samsung model `SM-S948B`, Android 17/API 37. These are values reported by this device, not assumptions about all Samsung models.
- Android reports calling, Bluetooth and eUICC/eSIM capabilities. Operator labels report Dialog and Airtel; this does not prove whether the Mobitel eSIM is installed, enabled, registered or voice provisioned. Subscriber numbers, SIM identifiers, private messages and call history were not requested.
- Phone Link is installed (reported version `1.26082.121.0`) and Windows Bluetooth services are running.
- PortAudio lists Samsung phone hands-free input/output endpoints, including WDM-KS endpoints. Listed endpoints can be stale or unavailable outside an active call; their presence does not demonstrate capture or injection. Default PC microphone accepts a 16 kHz mono format check.
- Aiden's existing Groq transcription explicitly forces English. Its normal speech engine and command executor are therefore deliberately not reused.
- Existing offline SAPI voices are English only. Fixed bilingual receptionist phrases are prepared separately; this does not establish natural Sinhala conversation quality.

Run the repeatable diagnostic without dialing or recording:

```powershell
.\.local\receptionist-venv\Scripts\python.exe scripts/diagnostics/check_receptionist_bridge.py
```

## What works in this prototype

- Guided English/Sinhala questions, switching response language when a turn contains Sinhala script or English letters. This is a short form-filling conversation, **not yet natural open-ended bilingual dialogue**. A caller providing all information in one turn will still be asked the remaining questions.
- AI introduction, explicit text consent, claimed name (never authenticated identity), reason, message and caller-claimed urgency. Replies never repeat arbitrary caller text.
- Deterministic concise summary, structured fields and consented caller turns stored locally in SQLite. Fields are marked untrusted; never feed these records into Aiden's tool-enabled conversation as instructions.
- Local console owner notification plus a Windows attention sound, with summary in the local inbox. This is not a phone push notification, verified owner delivery, owner acknowledgement, transfer or callback.
- One alert budget entry per call; at most three local alerts total per rolling ten minutes across calls/processes/restarts. Caller ID/name is not used as a trusted rate-limit key. Urgent alerts consume the same budget as normal completion notifications. If capped, the message still saves; the caller is not told a new alert was raised.
- Urgency is a bilingual keyword/yes-answer heuristic for human review. It cannot establish truth, reliably interpret negation/context, or guarantee detection. No emergency services are dialed. Callers are directed to local emergency services in general terms when a claim triggers the heuristic.
- Optional recording requires both the owner's `--record` flag and the caller's separate affirmative answer. Only subsequent caller turns are saved; this is a concatenation of caller microphone clips, not a full two-party call recording. Pre-consent audio is processed in RAM to recognize the answer and discarded. No caller audio is sent to a cloud service.
- `stop recording` / `පටිගත කිරීම නවත්වන්න` removes the recording from the ongoing saved call and prevents subsequent storage. `withdraw consent` / `අවසරය ඉවත් කරනවා` removes the ongoing saved call and clears buffers. No/ambiguous consent never enables storage. These phrases are explicit controls; recognition errors remain possible.
- Maximum fourteen processed caller turns and a three-minute conversation budget; input waits and capture respect the budget. A blocking local model/driver operation may finish after the deadline; this is not yet a telephony hard hang-up watchdog.
- Consent-based incremental checkpoints, at most 100 retained calls, seven-day expiry when the inbox opens/saves/reads. Retention does not run while the program is stopped. Owner deletion includes the call, transcript and recording. Anonymous alert-budget entries are kept separately for up to a day so deletion does not bypass limits.

## Run locally

Typed simulation requires only Python's standard library on the success path and does not need API keys or Aiden's cloud database. Existing Aiden environments are left untouched.

```powershell
.\run_receptionist.ps1 --text
.\run_receptionist.ps1 --text --language en
.\run_receptionist.ps1 --inbox
.\run_receptionist.ps1 --delete CALL_ID
```

Use fictional caller details for testing. Default storage and prepared voice/model assets live in ignored `.local/receptionist/`. The optional voice environment lives in `.local/receptionist-venv/`. CLI settings are explicit arguments, not new environment variables; `.env` and `get_settings()` are not used by this mode.

To reproduce the optional voice setup (downloads software/model assets; no carrier/service purchase):

```powershell
python -m venv .local/receptionist-venv
.\.local\receptionist-venv\Scripts\python.exe -m pip install -r requirements-receptionist.txt
.\.local\receptionist-venv\Scripts\python.exe -c "from faster_whisper.utils import download_model; download_model('small', output_dir='.local/receptionist/models/small')"
.\run_receptionist.ps1 --prepare-voices
.\run_receptionist.ps1 --devices
.\run_receptionist.ps1 --voice
# Optional separate request for caller recording consent:
.\run_receptionist.ps1 --voice --language si --record
```

`--prepare-voices` uses online Edge TTS **only for source-controlled public fixed phrases**, with English Guy and Sinhala Sameera voices. It sends no caller/owner data. Playback uses the downloaded assets offline. Phrase hashes invalidate obsolete assets. No online TTS requests occur in the call flow. If preparation fails, typed simulation remains usable; runtime does not silently fall back to cloud STT/TTS.

Voice uses local multilingual faster-whisper on CPU/int8, auto-detecting each turn (`language=None`, transcription rather than translation). English-only models are rejected. **The small model failed the first synthetic Sinhala phrase test** despite detecting Sinhala; it is not acceptable as evidence of working Sinhala voice support. Sinhala accuracy, mixed-language speech, accents, noise, hallucinations and latency require representative speaker tests. Do not assume a model's language list proves useful quality. A larger locally validated model may be necessary.

The additional `turbo` model (about 1.62 GB) is available locally for comparison with `--model .local/receptionist/models/turbo`. It also failed the short automatic Sinhala test, misdetecting the language and producing the wrong script. It is deliberately not promoted as the default or as a solution. Runtime rejects language guesses outside English/Sinhala and empty/low-confidence or unrelated-script output instead of accepting it as caller information. This reduces some errors; it does not validate the remaining transcription.

If representative local Sinhala tests continue to fail, another locally validated Sinhala ASR model or an explicitly approved cloud transcription option is necessary. [Google's current language matrix](https://docs.cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages) lists `si-LK` with Chirp/Chirp 2, including `asia-southeast1`. This is an investigation option, not a quality, streaming or code-switching guarantee. Caller audio must not be uploaded, billing enabled or credentials reused without owner approval. No such cloud transcription test has been run.

Press Enter before each caller turn, then speak for up to twelve seconds. This deliberate push-to-talk simulation prevents the receptionist from transcribing its own previous output. It has no barge-in, streaming VAD turn-taking or live phone transport. `--input-device` and `--output-device` choose local audio indices; indices may change on reconnect. They do not enable Phone Link call handling automatically.

The prototype refuses voice mode while Aiden's main/guardian Windows mutex is present. Stop the normal assistant yourself before a speaker test. No assistant process was stopped automatically. This protects against caller audio activating the owner's wake-word commands, but a mutex check is not an OS sandbox or a complete defence against another listener starting mid-capture. Do not run privileged voice listeners alongside telephone audio.

## Security boundary and remaining hardening

The receptionist has no LLM tool calling, shell/eval, arbitrary callbacks, database credentials, owner context, command executor, personal memory, or network listener. Only fixed public phrases can be spoken, regardless of language or prompt-injection wording. Keyword blocking is a convenience; the actual protection is the absence of privileged operations and sensitive context. Caller text can still contain malicious instructions in stored fields, so owner tooling must render it as inert untrusted text.

A separate Python process/virtual environment running as the owner's Windows user is **not a strict operating-system security boundary**. Before real unknown callers: run a dedicated restricted Windows account or suitable isolated worker, restrict its filesystem to model/assets/inbox, deny access to the main assistant's local API and private files, remove inherited secrets and cloud credentials, deny runtime outbound networking, and use only private call audio endpoints. A Python virtual environment does not provide these restrictions. Keep a trusted owner-side notification/inbox adapter with a narrowly defined schema and independent rate limit; never give the worker Aiden's general API access. No claim of production isolation is made by this prototype.

Current SQLite data is local plaintext protected only by existing Windows filesystem/account permissions. It is excluded from Git, not automatically encrypted or protected from other programs running as the owner. Establish a dedicated data directory/ACLs and retention/consent policy before collecting real callers. No legal conclusion about recording consent is implied. Backups and exports need the same handling. No dashboard/API integration was added because the existing backend grants broad personal-assistant capabilities and does not independently authenticate callers.

## Route using existing hardware first

Proposed chain, with each unproven link explicitly gated:

`Caller → original Dialog number → network no-answer diversion (~30 s) → secondary Mobitel voice line on Samsung → Bluetooth/Phone Link hands-free audio → private local audio adapter → restricted Aiden receptionist → owner inbox`

1. Dialog documents no-answer diversion at **about 30 seconds** and ordinary package billing. It forwards to a **telephone number**, not a Windows IP address, microphone, SIP URL or WhatsApp account. The public page does not establish a configurable 15-second timer, exact cross-network costs, caller-ID preservation, or eligibility on this particular subscription. Confirm those with Dialog before activating. Do not use a blanket cancellation code: it could remove existing voicemail/missed-call routes.
2. The Mobitel eSIM is a potential receiving telephone line, not a programmable audio bridge. First confirm, with the owner's approval, that it is active for inbound voice and can receive while the Dialog subscription on the same handset is ringing/busy/forwarding. Dual-SIM/dual-standby, call waiting and VoLTE behaviour are device/network specific; eSIM capability alone proves none of these. Airtel data service should stay untouched. An independent caller/phone is needed for a realistic forwarding test.
3. Phone Link officially supports cellular calls over Bluetooth. This is the first zero-new-hardware experiment because corresponding endpoints are present. It does not provide a documented receptionist PCM/auto-answer API merely by being installed. Need to prove both directions, endpoint accessibility while in a call, exclusive routing, answer/hang-up behaviour, reconnection and codec rates. The current push-to-talk prototype is not yet this adapter.
4. ADB/scrcpy is not a substitute. Android restricts normal applications' access to cellular uplink/downlink audio. Newer scrcpy has `voice-call` capture options, but that is not proof they work on this Samsung or that PC microphone audio can be injected back into a call. No scrcpy software was installed or capture started. Do not root the phone or enable broad accessibility permissions as a shortcut.
5. A USB-C cable normally provides ADB/data/charging, not a bidirectional cellular sound card. A carefully designed wired headset-audio bridge could be investigated only if Bluetooth fails; USB audio adapters/wiring/levels and call controls require separate proof. A generic 4G data dongle is not automatically a voice gateway.

### If the existing phone bridge fails

A compatible cellular **voice** gateway can bridge a secondary SIM's incoming calls to local SIP/RTP, then a restricted PC media worker. Vendor documentation demonstrates that this class of device exists, not that a specific inexpensive unit supports Sri Lankan bands, Dialog/Mobitel VoLTE profiles or current carrier policy. Confirm model-specific support and local telecom requirements before recommending or buying anything. Many gateways require a physical SIM; the Mobitel eSIM cannot simply be inserted or assumed transferable. Any reissue/move requires owner and carrier approval.

Only after those options, investigate a provider-managed local telephone destination/SIP trunk. Need verified Sri Lankan inbound-number availability, Dialog's permission/cost for diversion to that number, media transport to Windows, privacy terms and charges. An overseas virtual number is not equivalent to a local one. No numbers or services have been purchased. A local SIP bridge need not expose Aiden's personal HTTP API publicly.

WhatsApp calls are app-based calls, not the cellular leg. Dialog's cellular diversion does not turn them into forwarded WhatsApp calls; Android dialer APIs and Phone Link cellular support should not be assumed to automate WhatsApp. WhatsApp integration is outside this prototype.

## Approved-live-test gates

No live call has been placed/answered/recorded and no forwarding setting queried or modified. Before changing forwarding, the lowest-impact next test is an **owner-approved direct inbound call to the secondary line**, without diversion:

1. Confirm the owner-selected receiving subscription and a cooperating test caller. Use fictional details, disable recording, keep main Aiden stopped, keep Airtel untouched.
2. Manually answer through Phone Link. Verify the remote party can hear the PC microphone and the PC can hear them. Then verify the media adapter can access the isolated RX and TX audio endpoints; speaker loopback alone is insufficient.
3. Send one fixed, non-sensitive receptionist test phrase to the caller, and receive/transcribe one consented test answer locally. Check echo, latency, Bluetooth loss and hang-up. Do not inspect contacts/call history or route desktop/system audio into the call.
4. Only if that succeeds, prepare a reviewable forwarding change with exact source SIM, target number, current route backup, requested timer, billing confirmation and restoration instructions. Obtain explicit owner approval before applying it. Test an independent call to Dialog while the owner lets it ring. Verify caller ID and no loops.
5. Add auto-answer, hard call timeouts, transport health checks, controlled owner escalation/acknowledgement and failure routing before unattended use. A local console chime cannot reach an owner away from the PC. External push/SMS/callback destinations and costs must be explicitly approved; caller text must never set them.

## Failure expectations

| Failure | Current consequence / required real-call design |
| --- | --- |
| PC off, asleep or prototype stopped | No receptionist. Carrier diversion can still forward; it cannot detect PC health. Need receiving-line voicemail or a PBX/gateway fallback independent of Windows. |
| Internet down after assets/models prepared | Local recognition/playback still possible; cellular/Bluetooth/local-LAN operation must be tested. Cloud push/provider routes may fail. Preparation cannot run offline. |
| Bluetooth/USB/Phone Link disconnect | No proven media route; do not answer automatically without readiness. Reconnect and fallback need testing. |
| Audio/model/storage error | Prototype ends without promising a new saved message. Previous consented checkpoints may remain. Production needs a safe announcement and bounded hang-up. |
| Secondary SIM unreachable/busy or same-handset concurrency fails | Forwarding may fail or reach its voicemail. No automatic recovery or rerouting is assumed. |
| Owner does not acknowledge / alert quota exhausted | Save the permitted message, state unavailability, never loop callbacks or claim delivery. |
| Urgency missed or malicious caller lies | Heuristic is advisory; global limits cap disruption. This is not a safety-critical emergency service. |

## Sources reviewed

- [Dialog: Call Diversion](https://dialog.lk/value-added-services/call-diversion) — unanswered timing and package-rate billing.
- [Microsoft: Make and receive phone calls from your PC](https://support.microsoft.com/en-us/windows/apps/make-and-receive-phone-calls-from-your-pc) — Bluetooth cellular calling.
- [Android: Sharing audio input](https://developer.android.com/media/platform/sharing-audio-input) — voice-call capture restrictions.
- [scrcpy audio documentation](https://github.com/Genymobile/scrcpy/blob/master/doc/audio.md) and [PC microphone forwarding issue](https://github.com/Genymobile/scrcpy/issues/3880) — distinguish capture from a complete two-way bridge.
- [Yeastar cellular voice gateways](https://www.yeastar.com/voip-gsm-gateway) — the cellular-to-SIP hardware class; not a purchase recommendation or carrier-compatibility guarantee.
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) — local multilingual transcription implementation.
- [Microsoft Sinhala voice listing](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support) — Sinhala Sameera/Thilini voice names; not proof of offline Windows SAPI availability.

## Verification log

- Full backend suite: 425 passed, including 37 receptionist cases; eight existing dependency/deprecation warnings. The final speech-language rejection change was also covered by the focused receptionist suite.
- Typed CLI: completed a fictional call, read its consented summary, deleted it successfully using a temporary inbox.
- Separate voice environment installed without modifying Aiden's environments. OSV package/version lookup across its 38 installed runtime dependencies reported no known advisories at check time; this is not a security guarantee.
- Prepared all 32 fixed English/Sinhala public phrases. Caller audio never went to the TTS provider.
- Local model initialized without opening a microphone. Synthetic English `Thank you. Who is calling?` transcribed correctly with network connections disabled in the test; initial inference took about 3.3 seconds.
- The small model detected Sinhala for `ස්තුතියි. කතා කරන්නේ කවුද?` but returned incoherent text; initial inference took about 49.5 seconds. This fails Sinhala voice acceptance. Typed Sinhala conversation and synthesized Sinhala prompts are separate from recognition quality.
- A separate turbo comparison transcribed the English short sample correctly (about 21.4 seconds on CPU) but misdetected the short Sinhala sample as Thai and produced the wrong script (about 12.4 seconds). These are isolated synthetic timings, not production latency benchmarks. Neither tested model has passed Sinhala voice acceptance.
- A further turbo probe with forced Sinhala still returned the wrong script; the longer Sinhala consent phrase was auto-detected as Tamil and also transcribed incorrectly. Forcing a language or lengthening a sample did not solve these synthetic failures. Native-speaker recording and voice-quality validation remain necessary; synthetic failure alone does not establish performance on every real speaker.
- Both cached public English and Sinhala name questions decoded and played through the configured speaker with Python network connections disabled.
- Default speaker played a short quiet test tone. Default microphone captured two seconds/64,000 PCM bytes in RAM; local recognition completed, no transcript content was displayed, and no recording was saved.
- Read-only bridge diagnostic found one authorized phone; Samsung phone hands-free RX/TX format checks accepted 16 kHz mono. This did not open or test a cellular call.

A real bilingual caller session, live phone media, forwarding, remote notification and outage failover remain acceptance tests; no unit test can certify them.
