import React, { useEffect, useMemo, useState } from 'react'
import { AlertCircle, Check, Loader2, Play, RefreshCw, Search, Square, Volume2 } from 'lucide-react'

import api from '../../lib/api'
import useVoicePreview from '../../hooks/useVoicePreview'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Label } from '../ui/label'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '../ui/select'

export const SAMPLE_TEXT = "Hey, I'm Aiden. <breath> This is how I sound."
const EDGE_SAMPLE_TEXT = "Hey, I'm Aiden. This is how I sound."

const PROVIDERS = [
  { id: 'gemini', label: 'Gemini', note: 'Expressive, streams as it speaks' },
  { id: 'edge', label: 'Edge', note: 'Free Microsoft neural voices' },
]

const STYLE_PRESETS = [
  'warm, calm and quietly confident',
  'bright, crisp and confident',
  'relaxed, friendly, low-key',
  'warm, calm, gently amused',
  'warm, playful and expressive',
  'playful and upbeat',
  'calm, thoughtful and unhurried',
  'gentle, soft and reassuring',
]
const CUSTOM = '__custom__'

const JITTER_STEPS = [100, 200, 300, 400]
const EDGE_RATES = [0.8, 0.9, 1.0, 1.1, 1.15, 1.2, 1.3, 1.5]

const SPEECH_KEYS = ['tts_provider', 'gemini_tts_voice', 'gemini_tts_model', 'gemini_tts_style', 'gemini_tts_style_enabled', 'gemini_tts_jitter_ms', 'tts_voice', 'tts_rate']

// Same rules as expression.parse_tone on the server: a mood description, never an instruction.
const IMPERATIVE_RE = /\b(say|says|speak|read|voice|pronounce|narrate|recite|please|sound like|in a|in an|talk|talking|tell|be|use|sound|act|acting|whisper|shout|make|pretend|imitate|do|give|sing|try|like a|as a|as if)\b/i

export function validateStyle(value) {
  const text = String(value || '')
  if (!text.trim()) return { ok: false, error: 'Describe the voice in 2-8 words, for example "warm and relaxed".' }
  if (/[[\]<>{}]/.test(text)) return { ok: false, error: 'Remove brackets and tags; describe the mood in plain words.' }
  if (IMPERATIVE_RE.test(text)) {
    return { ok: false, error: 'Describe the mood, not an instruction. Avoid words like say, speak, be, use or "in a".' }
  }
  const cleaned = text.replace(/[^A-Za-z0-9,'\- ]/g, ' ').replace(/\s+/g, ' ').trim().replace(/^[ ,-]+|[ ,-]+$/g, '')
  const words = cleaned ? cleaned.split(' ') : []
  if (words.length < 2) return { ok: false, error: 'Use at least 2 words so the style is descriptive.' }
  if (words.length > 8) return { ok: false, error: 'Use at most 8 words.' }
  return { ok: true, value: cleaned }
}

const sentence = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) : text)
const rateLabel = (rate) => `${Number(rate).toFixed(Number(rate) === 1.15 ? 2 : 1)}x`
const near = (a, b) => Math.abs(Number(a) - Number(b)) < 0.001

const Field = ({ label, hint, htmlFor, children }) => (
  <div className="space-y-1.5">
    <Label htmlFor={htmlFor} className="text-sm font-medium text-white">{label}</Label>
    {children}
    {hint && <p className="text-xs text-white/45">{hint}</p>}
  </div>
)

const selectTrigger = 'border-white/10 bg-white/5 text-white'

const TestButton = ({ preview, id, onClick, label, disabled, compact = false }) => {
  const active = preview.key === id
  const loading = active && preview.status === 'loading'
  const playing = active && preview.status === 'playing'
  const Icon = loading ? Loader2 : playing ? Square : Play
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={onClick}
      disabled={disabled}
      aria-label={`${playing || loading ? 'Stop' : 'Test'} ${label}`}
      aria-pressed={playing || loading}
      className={`shrink-0 border-white/10 bg-white/5 text-white hover:bg-white/10 ${compact ? 'h-8 px-2.5 text-xs' : 'h-9 px-3 text-xs'}`}
    >
      <Icon className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
      <span className="ml-1.5">{loading ? 'Loading' : playing ? 'Stop' : 'Test'}</span>
    </Button>
  )
}

const VoiceCard = ({ voice, selected, preview, onSelect, onTest, disabledTest }) => {
  const meta = [voice.gender && sentence(voice.gender), voice.accent].filter(Boolean).join(' · ')
  return (
    <li
      className={`flex items-stretch gap-1 rounded-xl border transition-colors ${
        selected ? 'border-primary/70 bg-primary/10' : 'border-white/10 bg-white/[0.03] hover:border-white/20'
      }`}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        aria-label={`Use voice ${voice.name}`}
        className="min-w-0 flex-1 rounded-xl px-3 py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <span className="flex items-center gap-2">
          <span className="truncate text-sm font-semibold text-white">{voice.name}</span>
          {selected && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/20 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-primary">
              <Check className="h-3 w-3" aria-hidden="true" /> Selected
            </span>
          )}
        </span>
        {meta && <span className="mt-0.5 block text-[11px] text-white/45">{meta}</span>}
        <span className="mt-1 block min-h-[2rem] text-xs leading-4 text-white/60 line-clamp-2" title={voice.note}>
          {voice.note || ' '}
        </span>
      </button>
      <div className="flex items-center pr-2">
        <TestButton preview={preview} id={`gemini:${voice.id}`} label={voice.name} onClick={onTest} disabled={disabledTest} compact />
      </div>
    </li>
  )
}

const VoiceSkeleton = () => (
  <ul className="grid gap-2 sm:grid-cols-2" aria-hidden="true">
    {Array.from({ length: 6 }, (_, index) => (
      <li key={index} className="h-[86px] animate-pulse rounded-xl border border-white/10 bg-white/[0.04]" />
    ))}
  </ul>
)

const SpeechPanel = ({ settings, savedSettings, onChange }) => {
  const [options, setOptions] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [loading, setLoading] = useState(true)
  const [reloadKey, setReloadKey] = useState(0)
  const [query, setQuery] = useState('')
  const [customStyle, setCustomStyle] = useState(null) // text being typed; null = not in custom mode
  const preview = useVoicePreview()

  const speech = settings?.speech || {}
  const saved = savedSettings?.speech || {}
  const provider = speech.tts_provider || 'gemini'
  const model = speech.gemini_tts_model || ''
  const voice = speech.gemini_tts_voice || ''
  const style = speech.gemini_tts_style || ''
  const jitter = Number(speech.gemini_tts_jitter_ms ?? 200)
  const edgeVoice = speech.tts_voice || ''
  const edgeRate = Number(speech.tts_rate ?? 1.0)
  const noKey = provider === 'gemini' && options?.gemini?.has_api_key === false

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setLoadError('')
    api.getSpeechOptions()
      .then((data) => { if (!cancelled) setOptions(data) })
      .catch((error) => { if (!cancelled) setLoadError(error.message || 'Could not load voices.') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [reloadKey])

  const set = (key, value) => onChange(`speech.${key}`, value)

  const geminiVoices = options?.gemini?.voices
  const models = options?.gemini?.models
  const edgeVoices = options?.edge?.voices

  const filteredVoices = useMemo(() => {
    const list = geminiVoices || []
    const needle = query.trim().toLowerCase()
    if (!needle) return list
    return list.filter((item) => [item.name, item.gender, item.accent, item.note].join(' ').toLowerCase().includes(needle))
  }, [geminiVoices, query])

  const edgeGroups = useMemo(() => {
    const groups = {}
    ;(edgeVoices || []).forEach((item) => {
      const key = item.locale || 'Other'
      groups[key] = groups[key] || []
      groups[key].push(item)
    })
    return Object.entries(groups)
  }, [edgeVoices])

  const dirty = SPEECH_KEYS.some((key) => String(speech[key] ?? '') !== String(saved[key] ?? ''))

  // -- style select ---------------------------------------------------------
  const isPreset = STYLE_PRESETS.includes(style)
  const customMode = customStyle !== null || (!!style && !isPreset)
  const customText = customStyle !== null ? customStyle : style
  const customCheck = customMode ? validateStyle(customText) : { ok: true }

  const onStyleSelect = (value) => {
    if (value === CUSTOM) {
      setCustomStyle(style)
      return
    }
    setCustomStyle(null)
    set('gemini_tts_style', value)
  }

  const onCustomStyleChange = (value) => {
    setCustomStyle(value)
    const result = validateStyle(value)
    if (result.ok) set('gemini_tts_style', result.value)
  }

  // -- preview --------------------------------------------------------------
  const testGemini = (voiceId) => preview.toggle(`gemini:${voiceId}`, {
    provider: 'gemini',
    voice: voiceId,
    model: model || undefined,
    style: validateStyle(style).ok ? style : undefined,
    text: SAMPLE_TEXT,
  })
  const testEdge = () => preview.toggle(`edge:${edgeVoice}`, {
    provider: 'edge',
    voice: edgeVoice,
    rate: edgeRate,
    text: EDGE_SAMPLE_TEXT,
  })
  const testSelected = () => (provider === 'edge' ? testEdge() : testGemini(voice))
  const selectedKey = provider === 'edge' ? `edge:${edgeVoice}` : `gemini:${voice}`
  // Aiden skips a model for a while when its daily quota is spent; say which model is really speaking.
  const quota = options?.gemini?.quota
  const labelOf = (id) => ((models || []).find((item) => item.id === id)?.label || id)
  const spentEntry = (quota?.exhausted || []).find((entry) => entry.model === model)
  const fallbackNote = provider === 'gemini' && spentEntry && quota?.active_model && quota.active_model !== model
    ? `${labelOf(model)} has used its daily quota, so Aiden is speaking with ${labelOf(quota.active_model)} for now. It tries ${labelOf(model)} again automatically in about ${Math.max(1, Math.ceil(spentEntry.retry_after_s / 60))} min.`
    : ''
  const canTestSelected = (provider === 'edge' ? !!edgeVoice : !!voice) && !noKey
  const selectedBusy = preview.key === selectedKey && (preview.status === 'loading' || preview.status === 'playing')

  const edgeRates = EDGE_RATES.some((rate) => near(rate, edgeRate)) ? EDGE_RATES : [...EDGE_RATES, edgeRate].sort((a, b) => a - b)
  const jitterSteps = JITTER_STEPS.includes(jitter) ? JITTER_STEPS : [...JITTER_STEPS, jitter].sort((a, b) => a - b)
  const modelList = models || []
  const modelNote = modelList.find((item) => item.id === model)?.note

  const providerCards = PROVIDERS.some((item) => item.id === provider)
    ? PROVIDERS
    : [...PROVIDERS, { id: provider, label: sentence(provider), note: 'Configured outside this panel' }]

  return (
    <section className="space-y-6" aria-label="Speech settings">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-base font-semibold text-white">
            <Volume2 className="h-4 w-4 text-primary" aria-hidden="true" /> Text-to-speech
          </h3>
          <p className="mt-1 text-xs text-white/50" role="status" aria-live="polite">
            {dirty
              ? 'Unsaved changes. Press Save to use them for the next spoken reply.'
              : 'Saved. Changes apply to the next spoken reply, no restart needed.'}
            {' '}Choosing a voice is free; only Test uses your Gemini credits.
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          onClick={testSelected}
          disabled={!canTestSelected}
          aria-pressed={selectedBusy}
          className="h-9 shrink-0 rounded-xl bg-primary px-3 text-xs font-semibold text-slate-950 hover:bg-primary/90"
        >
          {preview.key === selectedKey && preview.status === 'loading'
            ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            : selectedBusy ? <Square className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" /> : <Play className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />}
          {selectedBusy ? 'Stop' : 'Test selected'}
        </Button>
      </div>

      <div role="radiogroup" aria-label="Speech provider" className="grid gap-2 sm:grid-cols-2">
        {providerCards.map((item) => {
          const active = provider === item.id
          return (
            <button
              key={item.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => { preview.stop(); set('tts_provider', item.id) }}
              className={`rounded-xl border px-4 py-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                active ? 'border-primary/70 bg-primary/10' : 'border-white/10 bg-white/[0.03] hover:border-white/20'
              }`}
            >
              <span className="flex items-center justify-between">
                <span className="text-sm font-semibold text-white">{item.label}</span>
                {active && <Check className="h-4 w-4 text-primary" aria-hidden="true" />}
              </span>
              <span className="mt-0.5 block text-xs text-white/50">{item.note}</span>
            </button>
          )
        })}
      </div>

      {noKey && (
        <p
          data-testid="no-gemini-key"
          role="status"
          className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/10 px-3 py-2 text-xs text-amber-100"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>No Gemini API key is configured, so Aiden will speak with Edge instead. Add a key under AI &amp; Models to use Gemini voices. Test is disabled until then.</span>
        </p>
      )}

      {fallbackNote && (
        <p
          data-testid="tts-quota-fallback"
          role="status"
          className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/10 px-3 py-2 text-xs text-amber-100"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{fallbackNote}</span>
        </p>
      )}

      {preview.status === 'error' && (
        <p role="alert" className="flex items-start gap-2 rounded-lg border border-red-400/20 bg-red-400/10 px-3 py-2 text-xs text-red-200">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" /> {preview.error}
        </p>
      )}

      {loadError && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-400/20 bg-red-400/10 px-3 py-2 text-xs text-red-200">
          <span className="flex items-center gap-2"><AlertCircle className="h-3.5 w-3.5" aria-hidden="true" /> {loadError}</span>
          <Button type="button" size="sm" variant="outline" onClick={() => setReloadKey((n) => n + 1)} className="h-8 border-white/10 bg-white/5 text-xs text-white hover:bg-white/10">
            <RefreshCw className="mr-1.5 h-3 w-3" aria-hidden="true" /> Retry
          </Button>
        </div>
      )}

      {provider === 'gemini' && (
        <div className="space-y-5">
          <Field label="Model" hint={modelNote} htmlFor="speech-model">
            <Select value={model} onValueChange={(value) => set('gemini_tts_model', value)} disabled={loading && !modelList.length}>
              <SelectTrigger id="speech-model" aria-label="Gemini model" className={selectTrigger}>
                <SelectValue placeholder={loading ? 'Loading models...' : 'Select a model'} />
              </SelectTrigger>
              <SelectContent>
                {modelList.map((item) => (
                  <SelectItem key={item.id} value={item.id}>
                    {item.label}{item.note ? ` — ${item.note}` : ''}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>

          <div className="space-y-2">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <Label htmlFor="speech-voice-search" className="text-sm font-medium text-white">
                Voice <span className="font-normal text-white/45">({loading ? '...' : `${filteredVoices.length} English`})</span>
              </Label>
              <div className="relative w-full sm:w-64">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/40" aria-hidden="true" />
                <Input
                  id="speech-voice-search"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search voices"
                  className="h-9 border-white/10 bg-white/5 pl-8 text-sm text-white"
                />
              </div>
            </div>
            <div className="max-h-[22rem] min-h-[14rem] overflow-y-auto rounded-xl border border-white/10 bg-black/10 p-2" aria-busy={loading}>
              {loading ? <VoiceSkeleton /> : filteredVoices.length ? (
                <ul className="grid gap-2 sm:grid-cols-2" aria-label="Gemini voices">
                  {filteredVoices.map((item) => (
                    <VoiceCard
                      key={item.id}
                      voice={item}
                      selected={item.id === voice}
                      preview={preview}
                      onSelect={() => set('gemini_tts_voice', item.id)}
                      onTest={() => testGemini(item.id)}
                      disabledTest={noKey}
                    />
                  ))}
                </ul>
              ) : (
                <p className="px-2 py-6 text-center text-sm text-white/45">
                  {geminiVoices?.length ? 'No voices match your search.' : 'No voices available.'}
                </p>
              )}
            </div>
          </div>

          <Field label="Style direction" hint="On: the style below steers how each line is delivered. Off: expression comes from the inline tags only." htmlFor="speech-style-enabled">
            <Select value={speech.gemini_tts_style_enabled === false ? 'off' : 'on'} onValueChange={(value) => set('gemini_tts_style_enabled', value === 'on')}>
              <SelectTrigger id="speech-style-enabled" aria-label="Style direction" className={selectTrigger}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="on">On (default)</SelectItem>
                <SelectItem value="off">Off</SelectItem>
              </SelectContent>
            </Select>
          </Field>

          <Field label="Style" hint="Sets the mood for lines of six words or more (used when Style direction is On)." htmlFor="speech-style">
            <Select value={customMode ? CUSTOM : style} onValueChange={onStyleSelect}>
              <SelectTrigger id="speech-style" aria-label="Voice style" className={selectTrigger}>
                <SelectValue placeholder="Select a style" />
              </SelectTrigger>
              <SelectContent>
                {STYLE_PRESETS.map((item) => <SelectItem key={item} value={item}>{sentence(item)}</SelectItem>)}
                <SelectItem value={CUSTOM}>Custom...</SelectItem>
              </SelectContent>
            </Select>
            {customMode && (
              <div className="pt-1">
                <Input
                  aria-label="Custom style"
                  aria-invalid={!customCheck.ok}
                  aria-describedby="speech-style-error"
                  value={customText}
                  onChange={(event) => onCustomStyleChange(event.target.value)}
                  placeholder="e.g. warm, calm and quietly confident"
                  className={`bg-white/5 text-white ${customCheck.ok ? 'border-white/10' : 'border-red-400/60'}`}
                />
                <p
                  id="speech-style-error"
                  role={customCheck.ok ? undefined : 'alert'}
                  className={`mt-1 text-xs ${customCheck.ok ? 'text-white/45' : 'text-red-300'}`}
                >
                  {customCheck.ok ? '2-8 descriptive words, no brackets or instructions.' : `${customCheck.error} Not applied until valid.`}
                </p>
              </div>
            )}
          </Field>

          <Field label="Start buffer" hint="Audio buffered before playback starts. Lower starts faster; higher avoids glitches on a slow connection." htmlFor="speech-jitter">
            <Select value={String(jitter)} onValueChange={(value) => set('gemini_tts_jitter_ms', Number(value))}>
              <SelectTrigger id="speech-jitter" aria-label="Start buffer" className={selectTrigger}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {jitterSteps.map((ms) => <SelectItem key={ms} value={String(ms)}>{ms} ms{ms === 200 ? ' (default)' : ''}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
        </div>
      )}

      {provider === 'edge' && (
        <div className="space-y-5">
          <Field label="Voice" htmlFor="speech-edge-voice">
            <div className="flex items-center gap-2">
              <div className="min-w-0 flex-1">
                <Select value={edgeVoice} onValueChange={(value) => set('tts_voice', value)} disabled={loading && !edgeGroups.length}>
                  <SelectTrigger id="speech-edge-voice" aria-label="Edge voice" className={selectTrigger}>
                    <SelectValue placeholder={loading ? 'Loading voices...' : 'Select a voice'} />
                  </SelectTrigger>
                  <SelectContent className="max-h-72">
                    {edgeGroups.map(([locale, items]) => (
                      <SelectGroup key={locale}>
                        <SelectLabel>{locale}</SelectLabel>
                        {items.map((item) => (
                          <SelectItem key={item.id} value={item.id}>
                            {item.name}{item.gender ? ` (${item.gender})` : ''}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <TestButton preview={preview} id={`edge:${edgeVoice}`} label="Edge voice" onClick={testEdge} disabled={!edgeVoice} />
            </div>
          </Field>

          <Field label="Speed" hint="1.0x is normal speed. 1.15x is the previous default." htmlFor="speech-edge-rate">
            <Select value={String(edgeRate)} onValueChange={(value) => set('tts_rate', Number(value))}>
              <SelectTrigger id="speech-edge-rate" aria-label="Edge speed" className={selectTrigger}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {edgeRates.map((rate) => <SelectItem key={rate} value={String(rate)}>{rateLabel(rate)}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
        </div>
      )}
    </section>
  )
}

export default SpeechPanel
