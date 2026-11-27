# Speech voices (Settings -> Speech)

Settings -> Speech lets you pick Gemini or Edge, choose a voice from a list, and press **Test** to hear it in the
browser. Test never plays on the PC speakers. Only Test spends Gemini credits (at most 12 previews a minute); choosing
a voice is free. Press **Save** and the next spoken reply uses the new voice. No restart is needed.

## Editing the Gemini voice list: `config/tts_voices.json`

The file is re-read automatically when it changes, so edit it while Aiden runs and reopen the Speech tab.

```json
{
  "gemini": {
    "language_codes": ["en-US"],
    "models": [
      { "id": "gemini-3.8-flash-lite-tts", "label": "Flash Lite TTS", "note": "Fast, cheaper" }
    ],
    "voices": [
      { "id": "Fola", "name": "Fola", "gender": "female", "accent": "Northwest", "note": "Clear, friendly" },
      "Puck"
    ]
  }
}
```

| Field | Meaning |
| --- | --- |
| `gemini.voices` | The voice list. **If it has entries it is the list**, in the order written. Each entry is either a plain name (`"Puck"`) or an object. |
| `voices[].id` | The exact voice name the TTS API accepts (the voice library's `display_name`, for example `Fola`). Letters, digits, spaces, `-` and `_` only. Required. |
| `voices[].name` | Label shown in the UI. Defaults to `id`. |
| `voices[].gender` | `female`, `male` or `neutral`. Optional. |
| `voices[].accent` | Optional, for example `Northwest`. |
| `voices[].note` | One-line description. Optional. |
| `gemini.models` | Optional model dropdown (`id`, `label`, `note`). Missing or empty uses the three built-in models. |
| `gemini.language_codes` | Only used when `voices` is empty: language codes fetched from the voice library. Default `["en-US"]`. |

Unknown voices and models are rejected by the preview, so a typo in `id` shows up as "not in the voice list".
Invalid JSON is ignored (a warning is logged) and the next source below is used.

### Where the list comes from

1. `gemini.voices` in `config/tts_voices.json`, when it is not empty.
2. Otherwise the Gemini voice library (`GET /v1beta/voices?type=prebuilt&language_code=en-US`), using your Gemini
   key, cached in memory for one hour.
3. Otherwise a built-in list (Fola plus the 30 prebuilt voices), which also works offline.

To get a bigger list, set `"voices": []` and Aiden fetches the English voices itself. The library has a few hundred
`en-US` voices, so a curated file is usually nicer to browse.

The currently configured voice and model always stay selectable, even if they are not in the list.

## Edge voices

The Edge list is every English neural voice from Microsoft, grouped by locale and cached for an hour. A short built-in
list is used when offline. Speed steps are 0.8x to 1.5x; 1.0x is normal speed and 1.15x (the default) is +15%.

## Style

Presets cover the common moods. **Custom...** accepts 2-8 descriptive words (for example
`warm, calm and quietly confident`) with no brackets and no instructions such as "say" or "in a voice". The style is
sent as a leading `[style]` only for lines of six or more spoken words, because the model sometimes reads the style
aloud on very short lines.
