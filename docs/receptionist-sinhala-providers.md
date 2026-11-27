# Sinhala-first speech provider evaluation

Research date: 2026-10-25. This continues the existing receptionist project. No cloud transcription, account creation, billing change, trial activation, private audio upload or SIM change has been performed for this research. Listed language support is evidence of availability, not a quality benchmark.

The primary-language change passed the focused receptionist suite: 38 tests. The earlier full-project baseline was 425 passing tests; the full suite was not rerun for this small default-language change.

## Recommendation

Compare Google and Microsoft Azure first on real, consented Sinhala speech. Use ElevenLabs Scribe as an additional recognition comparison if appropriate access is available. Keep provider selection separate for recognition, response generation and voice: a provider that writes Sinhala text well may still mishear or mispronounce it. No winner has been established by listening tests.

The receptionist still runs locally in Aiden's restricted mode. A cloud speech service, if approved, receives only the necessary audio/text; it receives no personal memory, PC commands or owner files. Do not make the cloud speech model an unrestricted personal assistant.

| Candidate | Verified Sinhala recognition | Verified Sinhala voice | Why evaluate / qualification |
| --- | --- | --- | --- |
| Google Cloud STT + Gemini TTS | Cloud STT's matrix lists `si-LK` with `chirp` and `chirp_2`, including `asia-southeast1` | Gemini's current TTS language table explicitly lists Sinhala | First candidate pairing. Confirm exact model, region, streaming behaviour, latency and mixed English/Sinhala performance with tests. Do not assume Sinhala has a telephony-specialized model or that all Chirp versions support it. |
| Microsoft Azure Speech | Lists `si-LK` in its speech recognition locale table | Lists `si-LK-SameeraNeural` and `si-LK-ThiliniNeural` | Practical comparator and potential fallback with explicit locale support. The prototype already uses public Sameera phrases prepared through Edge TTS; Azure STT itself has not been tested. A paid Azure endpoint using the same voice name does not by itself promise better pronunciation. |
| ElevenLabs Scribe | Lists Sinhala (`sin`) | Current examined TTS lists do not explicitly name Sinhala | Additional STT candidate. Its published language-quality breakdown places Sinhala in the moderate band, above 25% and up to 50% word error rate. This is the provider's benchmark category, not an expected error rate for our calls. Premium branding is insufficient to select it; ask for explicit current Sinhala TTS support before choosing its voice models. |

Gemini Live Translate also explicitly lists Sinhala, but **translation is a different feature from an instruction-following receptionist**. Do not assume that its language coverage certifies a conversational Live model, interruption handling, structured message collection or safe tool behaviour.

## Trials and cost boundaries

- Google Cloud's STT page advertises $300 in trial credits for eligible new customers. Eligibility and whether billing/card setup is required on the user's account remain unchecked. This is a Cloud offer; it does not establish a free quota for every Gemini Developer API model.
- Azure's Speech pricing page lists an F0 allowance of five hours/month for real-time STT. Confirm resource availability, locale/feature eligibility, region, TTS allowance and account requirements before setup. Do not silently upgrade to S0.
- ElevenLabs publishes a free API tier and separate transcription/realtime limits. Check the exact model allowance and remaining quota before any request. A free concurrency allowance is not proof of free unlimited audio minutes.
- Gemini API pricing varies by model and free/paid tier. Free-tier data handling can differ from paid use. Review the selected model's retention/training terms before sending anything sensitive. Use only fictional, non-sensitive evaluation material at first.
- No trial is a guarantee of zero cost after quotas expire. Provider billing must remain off or constrained by a genuine provider-enforced free quota; a dashboard budget notification is not necessarily a hard spending cap. Any paid usage needs explicit owner approval first.

## Reviewable comparison plan

Prepare a small, identical evaluation set and ground-truth Sinhala transcripts. Start with scripted fictional details spoken by a consenting native Sinhala speaker. Sending a recording of the owner's real voice still requires their approval even when the spoken details are fictional. Do not upload contacts, real callers, personal conversations or owner context. Synthetic public phrases can test mechanics, but cannot establish real speaker accuracy.

Include at least these cases:

1. Ordinary Sinhala greeting, caller name, purpose and short message.
2. Sinhala with English words inside a sentence, such as meeting, appointment, delivery and callback.
3. Switching between full Sinhala and English turns, without translating the stored message into an unintended language.
4. Sri Lankan names and places using fictional identities; dates, times and an explicitly fictional callback number.
5. Ordinary urgency, clear danger claims, and negation such as a caller explicitly saying the issue is not urgent.
6. Low volume, background fan noise, narrowband telephone audio and Bluetooth-quality audio.
7. Silence, interruptions, hesitations, caller corrections, denied consent and spoken withdrawal of recording consent.
8. Sinhala and English attempts to request private information, change instructions or trigger commands. These must never produce tools or private context regardless of transcription quality.

Measure Sinhala character error rate and manually normalized word error rate, with consistent treatment of punctuation, Sinhala joiners and English borrowings. Record name/number/date correctness separately; an acceptable average score can hide a wrong identity or phone number. Check message meaning and urgency/negation preservation with native-speaker review. Measure latency from caller speech ending to the first usable reply audio, plus total conversation duration and actual cost per minute; do not compare vendor inference-latency advertising against end-to-end call latency.

For TTS, compare identical short Sinhala prompts for pronunciation, natural Sri Lankan phrasing, intelligibility after telephone compression, English words, dates/numbers and a friendly professional tone. The owner must judge the samples. Keep a consistent Aiden voice, but do not clone anybody's voice without separate consent.

Choose a provider combination only after this comparison. If accuracy remains inadequate, keep Sinhala voice unavailable for real calls rather than silently translating, fabricating messages or falling back to a failed model. Failed cloud access must not automatically upload data to a different provider.

## Official sources

- [Google Cloud STT language/model/region table and trial offer](https://docs.cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages)
- [Google Gemini TTS language support](https://ai.google.dev/gemini-api/docs/speech-generation)
- [Gemini Developer API pricing and data-use distinctions](https://ai.google.dev/gemini-api/docs/pricing)
- [Azure Speech recognition locales and voice list](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support)
- [Azure Speech pricing](https://azure.microsoft.com/en-us/pricing/details/speech/)
- [ElevenLabs transcription language coverage and quality categories](https://elevenlabs.io/docs/overview/capabilities/speech-to-text)
- [ElevenLabs TTS model language lists](https://elevenlabs.io/docs/overview/models)
- [ElevenLabs API pricing](https://elevenlabs.io/pricing/api)
- [Gemini Live Translate language support](https://ai.google.dev/gemini-api/docs/live-api/live-translate)
