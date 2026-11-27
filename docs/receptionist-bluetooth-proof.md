# Bluetooth call-audio proof

The first prototype uses the Windows PC as the external Bluetooth bridge, as requested. It does not require rooting or unlocking the connected Galaxy A53. It uses already exposed Windows phone hands-free audio endpoints. It does not implement its own HFP signalling stack and does not establish/answer a call automatically; a manually answered Bluetooth call is a prerequisite.

```powershell
.\run_bluetooth_bridge.ps1
# Read-only audio endpoint listing:
.\run_bluetooth_bridge.ps1 -List
```

## Owner-operated test

1. Pair the A53 with Windows for calls and make sure the call audio can be routed to the PC. The initial test may use Phone Link to establish that route; this app is the media proof, not a complete Phone Link replacement.
2. Stop Aiden's normal assistant/guardian yourself. The app refuses audio operations while those processes' mutexes are present.
3. Arrange a direct inbound test call to the A53's SIM with a cooperating person. Do not enable forwarding for this initial test. The caller may incur their ordinary call charge. Manually answer and route call audio to the PC.
4. Select the A53's correct phone endpoint by its Bluetooth name. A paired name does not prove it is the currently connected phone. The app never selects a default PC microphone, speaker or arbitrary headset.
5. Check formats and select a supported rate. A format check does not prove that live call audio can be opened or shared with another Windows application.
6. Confirm the cooperating test caller in the app and click **Measure input · 3 sec**. Ask the caller to speak. Only aggregate level statistics are calculated; no audio is saved, played on PC speakers, transcribed or uploaded. Non-zero levels alone do not prove intelligible remote speech.
7. Click **Send fixed Sinhala / English test phrase**. It decodes the previously prepared public name question locally and writes it to the selected phone output. The remote caller must confirm what they heard. This distinguishes actual digital delivery from a merely accepted output stream.

If the endpoint cannot open during the call, report that failure rather than switching to a PC microphone/speaker loopback. Windows or Phone Link may reserve the device or fail to expose usable media; that remains a legitimate failure of this route. A successful Windows test does not prove ESP32 interoperability.

The GUI has a stop button, only runs one bounded audio operation at a time, checks device identity after refresh/reconnect, and stops if normal Aiden starts. The app contains no network client, voice AI provider, arbitrary file selector, outbound dial action, phonebook lookup or persistent recording. Incoming audio is transient in the audio driver's buffers while level statistics are calculated. No SIP server or public HTTP endpoint is opened.

## Target architecture after the audio proof

The carrier rings the primary Dialog subscription on the S26 Ultra first. If unanswered, approved domestic conditional forwarding would deliver the call to a secondary local subscription in the A53. The S26 itself is not an audio relay. The A53 exchanges call audio with an external HFP bridge. The first bridge is Windows; a dedicated ESP32 with Bluetooth Classic is a later experimental replacement, not part of this working prototype.

The future bridge would use an authenticated encrypted internet connection to a restricted cloud receptionist: session/consent controller → validated Sinhala/English STT → restricted receptionist LLM → server-side action/reply validation → Gemini 3.8 Flash TTS → audio returned through the bridge and A53 to the caller. Consent-based storage and independently rate-limited owner notifications are separate outputs. The LLM never receives the personal assistant's command tools, private memory or filesystem access. Provider approval, caller privacy handling, two-way streaming, codecs, jitter, disconnect handling and cloud fallback remain required work.

Original ESP32 HFP APIs support call control and incoming/outgoing audio over HCI, which makes the hardware direction plausible. An ESP32-S3 or ESP32-C3 must not be substituted on the assumption that BLE is sufficient. No ESP32 has been purchased or flashed, and no end-to-end ESP32/Wi-Fi/cloud audio test has been performed.

## Validation status

Automated tests cover explicit phone pairing, rejection of ambiguous endpoints, hotplug changes, no default-audio fallback, owner confirmation, normal-assistant exclusion, aggregate-only input measurement and absence of network/control imports. Hardware inventory and GUI startup can be checked without a call. Actual A53 RX/TX audio and caller intelligibility remain untested until the owner conducts the steps above.

Development checks on 2026-10-25: full backend suite **434 passed** (eight existing dependency/deprecation warnings); focused receptionist suite **46 passed**. The GUI initialized and closed successfully without opening audio streams. A read-only device-name check identified the attached A53 as **SahiMobile**, matching Windows phone endpoints input 52/output 51 at inventory time; indices can change. The main Aiden/guardian was active during the final format check, and the proof correctly refused audio readiness checks rather than stopping the assistant or opening a stream. No live phone test has been completed.
