# Connected Samsung call-audio inspection

Read-only inspection on 2026-10-25. The authorized device identifies as **SM-A536E (Galaxy A53)**, not the previously mentioned A56. No subscriber identifiers, phone numbers, contacts, messages, call history or recordings were collected. No app was installed, no call was placed, and no settings, files, permissions or boot state were changed on the phone.

## Observations from this device

- Android 16, API 36; Samsung `s5e8825` / `universal8825` platform.
- Boot properties report a locked bootloader and green verified boot. The inspection has ADB shell UID 2000, not privileged audio access. SELinux is enforcing.
- `/vendor/etc/audio_policy_configuration.xml` declares `Voice Call Mic` (`AUDIO_DEVICE_IN_VOICE_CALL`) as an input and routes it to `primary-in`.
- The separate `/vendor/etc/audio_policy_configuration_base.xml` declares `Telephony Rx`, `Telephony Tx`, and an `incall_music_uplink` mix port using `AUDIO_OUTPUT_FLAG_INCALL_MUSIC`. It declares a route from that mix port to `Telephony Tx`.
- **The first configuration does not include the base configuration.** Finding the base file does not establish that its routes are loaded by the running audio service. Runtime selection has not been verified.
- Mixer configuration references include `bdmixer-apcall-rxse-callrec` and a path named `loopback_packet-incallmusic-mic`. The latter had no direct controls in the inspected declaration. These could be shared templates or internal system features; they are not proof of a usable capture/injection route.
- Audio device nodes are restricted to the system/audio identities. Reading the selected vendor HAL libraries was denied despite their visible directory entries; inspection did not attempt to override the denial. `/proc/asound/cards` and `/proc/asound/pcm` were also inaccessible.

## Conclusion

There is more device-specific evidence to investigate than simply inferring incompatibility from the Exynos chipset. However, there is **no demonstrated two-way cellular audio bridge**, and no basis to promise that an ordinary APK will work. Static call-recording or uplink declarations do not grant Android application permissions. Root alone is also not evidence that the necessary routing can be made functional.

A custom implementation would need to establish the active audio path and a supported privilege mechanism, then prove both directions on a consented test call: receive a known caller phrase, and send a fixed public response back into the cellular uplink. Success must be digital audio transport, not accidental speaker/microphone coupling. Do not root, unlock, modify SELinux, change the default dialer, grant privileged permissions or start call capture as an inferred next step. Those device changes and live-call tests require explicit owner approval.

The safest next development artifact is a narrowly scoped diagnostic app with its requested privileges clearly explained. It should not request contacts, SMS, outbound calling, unrelated storage or accessibility access as a workaround. A stock app's failure to obtain privileged call capture is expected from Android's documented permission boundary; repeatedly testing normal microphone APIs will not solve it. A privileged device-specific experiment is a separate decision, with the actual A53 firmware and unlock feasibility considered first.

## Repeat the static inventory

```powershell
.\.venv\Scripts\python.exe scripts/diagnostics/inspect_android_voice_paths.py --model SM-A536E
```

This checks only the explicitly selected model, prints metadata and selected static routing declarations, omits device serials, and performs no live audio operation. Vendor binary readability is checked by the ELF header rather than trusting adb's exit code.

Android's relevant boundary is documented in [sharing audio input](https://developer.android.com/media/platform/sharing-audio-input) and [CAPTURE_AUDIO_OUTPUT](https://developer.android.com/reference/android/Manifest.permission#CAPTURE_AUDIO_OUTPUT).
