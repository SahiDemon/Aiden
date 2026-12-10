# Aiden documentation

Start with [Windows setup](setup.md), then use [configuration](configuration.md) to enable the integrations you own.

| Guide | Use it for |
| --- | --- |
| [Setup](setup.md) | Prerequisites, installation, first launch, and updates |
| [Configuration](configuration.md) | Required services, microphones, LLMs, and optional hardware |
| [Troubleshooting](troubleshooting.md) | Startup, audio, dashboard, and service connection problems |
| [Architecture](architecture.md) | Assistant flow, module boundaries, persistence, and UI events |
| [Design](design.md) | Dashboard tone, timers, and visual consistency |
| [Design context](design-context.md) | Product context, visual direction, and motion guidance |
| [Changelog](CHANGELOG.md) | Project history |
| [Build and release](../scripts/release/README.md) | Executable definitions and installer commands |
| [Script directory](../scripts/README.md) | Utilities, diagnostics, and Windows helpers |
| [Contributing](../CONTRIBUTING.md) | Development commands, checks, and PR expectations |
| [Agent setup](agent-setup.md) | Setting up and verifying the repo as an AI coding agent: steps, checks and known traps |
| [Remote access](remote-access.md) | Using Aiden from your phone: Cloudflare Access, passkey approval, audit log |
| [Security](../SECURITY.md) | Credential handling and remote access |

## Integration guides

- [Receptionist prototype and phone feasibility](receptionist.md)
- [Receptionist call-flow diagram](receptionist-call-flow.md)
- [Bluetooth call-audio proof](receptionist-bluetooth-proof.md)
- [Speech voices and the voice list file](speech-voices.md)
- [Google Chirp TTS](guides/google-chirp-tts.md)
- [UPS monitoring](guides/ups-monitoring.md) — review the shutdown behavior before enabling
- [Personalized wake-word detection](guides/wake-word/personalized-v2.md)
- [Wake-word debugging](guides/wake-word/debugging.md)
- [Wake-word diagnostic toolkit](guides/wake-word/solution-summary.md)
- [Dashboard development](../dashboard/README.md)
- [Desktop app build](../scripts/release/README.md)

The wake-word guides describe specialized tuning workflows. Start with the default Vosk setup before collecting audio or training a custom model. Local model paths, thresholds, hardware addresses, and credentials are specific to each installation.
