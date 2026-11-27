# Aiden receptionist: proposed call flow

Status: target architecture. Windows audio proof is implemented; live call transport, cloud integration and ESP32 interoperability are not yet validated. Forwarding remains off unless explicitly approved and enabled by the owner.

```mermaid
flowchart TB
    Caller([Caller]) --> Main["Main Dialog number<br/>Rings on S26 Ultra"]
    Main -->|You answer| Normal[Normal conversation with you]
    Main -->|No answer · about 30 seconds| Forward["Dialog network<br/>Local unanswered-call forwarding"]
    Forward --> A53["Galaxy A53 + secondary local SIM<br/>Receives forwarded cellular call"]
    A53 <-->|Bluetooth HFP · two-way audio| Bridge["CUSTOM BLUETOOTH BRIDGE<br/>First proof: Windows PC<br/>Later target: original ESP32 with Bluetooth Classic"]
    subgraph Cloud["CLOUD-HOSTED AIDEN · RESTRICTED RECEPTIONIST"]
        Session["Call controller<br/>AI introduction · privacy notice<br/>Consent · timeouts · turn-taking"]
        STT["STT · speech to text<br/>Sinhala first + English<br/>Provider accuracy to be validated"]
        Rules["Input permission boundary<br/>Caller speech is untrusted data"]
        LLM["Restricted receptionist LLM<br/>Caller name · reason · message<br/>Caller-claimed urgency"]
        Validate["Server-side response and action validation<br/>No PC commands, private memory or file access"]
        TTS["TTS · text to speech<br/>Gemini 3.8 Flash TTS<br/>Sinhala reply audio"]
        Store[("Consented summaries and transcripts<br/>Optional recording · retention · deletion")]
        Alert["Controlled owner notification<br/>Urgency checks · persistent rate limits"]
        Session --> STT --> Rules --> LLM --> Validate --> TTS
        Validate --> Store
        Validate --> Alert
    end
    Bridge -->|Caller audio · encrypted internet| Session
    TTS -->|Reply audio · same connection| Bridge
    Alert --> Owner["Notification to you<br/>On S26 Ultra"]
    Session -.->|Bridge or cloud failure| Fallback["Configured fallback<br/>Voicemail or bounded termination"]
```

Reply audio returns through the bridge, A53 and the same forwarded cellular call to the caller. The S26 is not in the forwarded call's media path. Carrier conditional forwarding is distinct from Android app forwarding or sending a call over SIP.

The PC substitutes for the future ESP32 during the first proof. The current PC app measures input levels and sends a cached public phrase only. It does not yet stream caller audio to the cloud or answer calls automatically. See [the proof procedure](receptionist-bluetooth-proof.md).

The eventual A53 and bridge must stay powered with Bluetooth/cellular/internet connectivity. Gemini TTS alone neither receives a phone call nor recognizes caller speech. STT and LLM provider/model selection remain separate decisions. A cloud outage requires a deliberate fallback; no voicemail service is assumed to exist automatically.
