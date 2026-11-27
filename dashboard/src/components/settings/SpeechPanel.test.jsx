import React, { act, useState } from 'react'
import { createRoot } from 'react-dom/client'
import SpeechPanel, { SAMPLE_TEXT, validateStyle } from './SpeechPanel'
import api from '../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

jest.mock('../../lib/api', () => ({ getSpeechOptions: jest.fn(), previewSpeech: jest.fn() }))

// Radix Select needs pointer APIs jsdom lacks; a native <select> keeps the tests about behaviour.
jest.mock('../ui/select', () => {
  const React = require('react')
  const SelectTrigger = () => null
  const SelectItem = () => null
  const Select = ({ value, onValueChange, children, disabled }) => {
    let label
    let id
    const items = []
    const walk = (nodes) => React.Children.forEach(nodes, (node) => {
      if (!node || !node.props) return
      if (node.type === SelectTrigger) {
        label = node.props['aria-label']
        id = node.props.id
      } else if (node.type === SelectItem) {
        items.push(node)
      } else {
        walk(node.props.children)
      }
    })
    walk(children)
    return (
      <select id={id} aria-label={label} value={value} disabled={disabled} onChange={(event) => onValueChange(event.target.value)}>
        {items.map((item) => <option key={item.props.value} value={item.props.value}>{[].concat(item.props.children).join('')}</option>)}
      </select>
    )
  }
  const Passthrough = ({ children }) => <>{children}</>
  return { Select, SelectTrigger, SelectItem, SelectValue: () => null, SelectContent: Passthrough, SelectGroup: Passthrough, SelectLabel: () => null }
})

const OPTIONS = {
  current: { provider: 'gemini', voice: 'Fola' },
  gemini: {
    models: [
      { id: 'gemini-3.8-flash-lite-tts', label: 'Flash Lite TTS', note: 'Fast, cheaper' },
      { id: 'gemini-3.8-flash-tts', label: 'Flash TTS', note: 'Richer, slower' },
      { id: 'gemini-3.1-flash-tts-preview', label: '3.1 Flash TTS (preview)', note: 'Previous generation' },
    ],
    voices: [
      { id: 'Fola', name: 'Fola', gender: 'female', accent: 'Northwest', note: 'Clear, friendly and conversational' },
      { id: 'Puck', name: 'Puck', gender: 'male', accent: '', note: 'Upbeat, energetic, cheerful' },
      { id: 'Kore', name: 'Kore', gender: 'female', accent: '', note: 'Firm, direct, authoritative' },
    ],
  },
  edge: {
    voices: [
      { id: 'en-US-AvaNeural', name: 'Ava', locale: 'en-US', gender: 'Female' },
      { id: 'en-GB-SoniaNeural', name: 'Sonia', locale: 'en-GB', gender: 'Female' },
    ],
  },
}

const BASE = {
  speech: {
    tts_provider: 'gemini', gemini_tts_voice: 'Fola', gemini_tts_model: 'gemini-3.8-flash-lite-tts',
    gemini_tts_style: 'warm, calm and quietly confident', gemini_tts_jitter_ms: 200, tts_voice: 'en-US-AvaNeural', tts_rate: 1.2,
  },
}

let container
let root
let latest
let audios

const Harness = ({ initial = BASE }) => {
  const [settings, setSettings] = useState(initial)
  latest = settings
  const onChange = (path, value) => setSettings((prev) => {
    const [section, key] = path.split('.')
    return { ...prev, [section]: { ...prev[section], [key]: value } }
  })
  return <SpeechPanel settings={settings} savedSettings={initial} onChange={onChange} />
}

const flush = () => act(async () => { await Promise.resolve() })
const render = async (initial) => {
  await act(async () => root.render(<Harness initial={initial} />))
  await flush()
}
const byLabel = (label) => container.querySelector(`[aria-label="${label}"]`)
const click = (element) => act(async () => { element.click() })
const change = (element, value) => act(async () => {
  const proto = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(element, value)
  element.dispatchEvent(new Event(element instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
})
const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

beforeEach(() => {
  jest.clearAllMocks()
  api.getSpeechOptions.mockResolvedValue(OPTIONS)
  api.previewSpeech.mockResolvedValue(new Blob(['x'], { type: 'audio/wav' }))
  audios = []
  global.Audio = jest.fn((url) => {
    const audio = { url, play: jest.fn().mockResolvedValue(undefined), pause: jest.fn(), onended: null, onerror: null }
    audios.push(audio)
    return audio
  })
  global.URL.createObjectURL = jest.fn(() => 'blob:preview')
  global.URL.revokeObjectURL = jest.fn()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})
afterEach(() => { act(() => root.unmount()); container.remove() })

test('shows a skeleton while voices load, then every voice with gender, note and the selected one marked', async () => {
  const pending = deferred()
  api.getSpeechOptions.mockReturnValue(pending.promise)
  await render()
  expect(container.querySelector('[aria-busy="true"]')).not.toBeNull()
  expect(byLabel('Use voice Fola')).toBeNull()
  await act(async () => pending.resolve(OPTIONS))
  expect(byLabel('Use voice Fola')).not.toBeNull()
  expect(container.textContent).toContain('Female · Northwest')
  expect(container.textContent).toContain('Upbeat, energetic, cheerful')
  expect(byLabel('Use voice Fola').getAttribute('aria-pressed')).toBe('true')
  expect(byLabel('Use voice Puck').getAttribute('aria-pressed')).toBe('false')
  expect(container.textContent).toContain('3 English')
})

test('provider cards switch between Gemini and Edge and show the matching controls', async () => {
  await render()
  const radios = [...container.querySelectorAll('[role="radio"]')]
  expect(radios.map((r) => r.textContent.split('Expressive')[0].split('Free')[0].trim())).toEqual(['Gemini', 'Edge'])
  expect(radios[0].getAttribute('aria-checked')).toBe('true')
  expect(byLabel('Gemini model')).not.toBeNull()
  await click(radios[1])
  expect(latest.speech.tts_provider).toBe('edge')
  expect(radios[1].getAttribute('aria-checked')).toBe('true')
  expect(byLabel('Edge voice')).not.toBeNull()
  expect(byLabel('Gemini model')).toBeNull()
  expect([...byLabel('Edge speed').options].map((o) => o.value)).toEqual(['0.8', '0.9', '1', '1.1', '1.15', '1.2', '1.3', '1.5'])
  await change(byLabel('Edge voice'), 'en-GB-SoniaNeural')
  await change(byLabel('Edge speed'), '1.3')
  expect(latest.speech.tts_voice).toBe('en-GB-SoniaNeural')
  expect(latest.speech.tts_rate).toBe(1.3)
})

test('selecting a voice updates the draft but never calls the preview API', async () => {
  await render()
  await click(byLabel('Use voice Puck'))
  expect(latest.speech.gemini_tts_voice).toBe('Puck')
  expect(byLabel('Use voice Puck').getAttribute('aria-pressed')).toBe('true')
  expect(api.previewSpeech).not.toHaveBeenCalled()
  expect(container.textContent).toContain('Unsaved changes')
})

test('search filters the voice list', async () => {
  await render()
  await change(container.querySelector('input[type="search"]'), 'firm')
  expect(byLabel('Use voice Kore')).not.toBeNull()
  expect(byLabel('Use voice Puck')).toBeNull()
  await change(container.querySelector('input[type="search"]'), 'zzz')
  expect(container.textContent).toContain('No voices match your search.')
})

test('model is a dropdown of the served models and jitter is a fixed set of steps', async () => {
  await render()
  const model = byLabel('Gemini model')
  expect([...model.options].map((o) => o.value)).toEqual(['gemini-3.8-flash-lite-tts', 'gemini-3.8-flash-tts', 'gemini-3.1-flash-tts-preview'])
  expect(container.textContent).toContain('Fast, cheaper')
  await change(model, 'gemini-3.8-flash-tts')
  expect(latest.speech.gemini_tts_model).toBe('gemini-3.8-flash-tts')
  const jitter = byLabel('Start buffer')
  expect([...jitter.options].map((o) => o.value)).toEqual(['100', '200', '300', '400'])
  await change(jitter, '300')
  expect(latest.speech.gemini_tts_jitter_ms).toBe(300)
})

test('style is a preset select; Custom reveals an input that is validated like the backend', async () => {
  await render()
  const style = byLabel('Voice style')
  expect(style.value).toBe('warm, calm and quietly confident')
  await change(style, 'playful and upbeat')
  expect(latest.speech.gemini_tts_style).toBe('playful and upbeat')
  expect(byLabel('Custom style')).toBeNull()
  await change(byLabel('Voice style'), '__custom__')
  const input = byLabel('Custom style')
  expect(input).not.toBeNull()
  await change(input, 'Say this warmly')
  expect(byLabel('Custom style').getAttribute('aria-invalid')).toBe('true')
  expect(container.querySelector('[role="alert"]').textContent).toMatch(/instruction/i)
  expect(latest.speech.gemini_tts_style).toBe('playful and upbeat') // invalid text is never applied
  await change(byLabel('Custom style'), 'dry, witty and deadpan')
  expect(byLabel('Custom style').getAttribute('aria-invalid')).toBe('false')
  expect(latest.speech.gemini_tts_style).toBe('dry, witty and deadpan')
})

test('a saved style that is not a preset opens in Custom mode', async () => {
  await render({ speech: { ...BASE.speech, gemini_tts_style: 'dry, witty and deadpan' } })
  expect(byLabel('Voice style').value).toBe('__custom__')
  expect(byLabel('Custom style').value).toBe('dry, witty and deadpan')
})

test('validateStyle mirrors parse_tone rules', () => {
  expect(validateStyle('warm, calm and quietly confident')).toEqual({ ok: true, value: 'warm, calm and quietly confident' })
  expect(validateStyle('warm').ok).toBe(false)
  expect(validateStyle('one two three four five six seven eight nine').error).toMatch(/at most 8/)
  expect(validateStyle('calm [soft]').error).toMatch(/brackets/)
  expect(validateStyle('<breath> calm').ok).toBe(false)
  for (const bad of ['Say this warmly', 'in a cheerful voice', 'speak slowly', 'be dramatic and loud', 'sing it happily']) {
    expect(validateStyle(bad).ok).toBe(false)
  }
  expect(validateStyle('  ').ok).toBe(false)
  expect(validateStyle('warm; playful & light').value).toBe('warm playful light')
})

test('Test requests a browser preview with the sample, model and style, then plays it', async () => {
  await render()
  await click(byLabel('Test Puck'))
  expect(api.previewSpeech).toHaveBeenCalledTimes(1)
  expect(api.previewSpeech.mock.calls[0][0]).toEqual({
    provider: 'gemini', voice: 'Puck', model: 'gemini-3.8-flash-lite-tts',
    style: 'warm, calm and quietly confident', text: SAMPLE_TEXT,
  })
  expect(SAMPLE_TEXT).toContain('<breath>')
  expect(global.URL.createObjectURL).toHaveBeenCalled()
  expect(global.Audio).toHaveBeenCalledWith('blob:preview')
  expect(audios[0].play).toHaveBeenCalled()
  const stop = byLabel('Stop Puck')
  expect(stop.getAttribute('aria-pressed')).toBe('true')
  await act(async () => audios[0].onended())
  expect(byLabel('Test Puck').getAttribute('aria-pressed')).toBe('false')
  expect(global.URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview')
})

test('shows a loading state, stops on a second click and aborts the request', async () => {
  const pending = deferred()
  api.previewSpeech.mockReturnValue(pending.promise)
  await render()
  await click(byLabel('Test Puck'))
  expect(byLabel('Stop Puck').textContent).toContain('Loading')
  const signal = api.previewSpeech.mock.calls[0][1].signal
  await click(byLabel('Stop Puck'))
  expect(signal.aborted).toBe(true)
  expect(byLabel('Test Puck')).not.toBeNull()
  await act(async () => pending.resolve(new Blob(['x'])))
  expect(global.Audio).not.toHaveBeenCalled() // a late response is ignored
})

test('starting another preview stops the previous one first', async () => {
  await render()
  await click(byLabel('Test Puck'))
  await click(byLabel('Test Kore'))
  expect(audios[0].pause).toHaveBeenCalled()
  expect(global.URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview')
  expect(api.previewSpeech).toHaveBeenCalledTimes(2)
  expect(byLabel('Stop Kore')).not.toBeNull()
  expect(byLabel('Test Puck')).not.toBeNull()
})

test('Test selected previews the chosen voice; Edge previews strip expression tags and send the speed', async () => {
  await render()
  await click([...container.querySelectorAll('button')].find((b) => b.textContent.includes('Test selected')))
  expect(api.previewSpeech.mock.calls[0][0].voice).toBe('Fola')
  await click([...container.querySelectorAll('[role="radio"]')][1])
  await click([...container.querySelectorAll('button')].find((b) => b.textContent.includes('Test selected')))
  const edgeBody = api.previewSpeech.mock.calls[1][0]
  expect(edgeBody).toEqual({ provider: 'edge', voice: 'en-US-AvaNeural', rate: 1.2, text: "Hey, I'm Aiden. This is how I sound." })
  await click(byLabel('Stop Edge voice')) // the same test button toggles playback off
  await click(byLabel('Test Edge voice'))
  expect(api.previewSpeech).toHaveBeenCalledTimes(3)
})

test('preview failures show the server message in an alert and playback errors are handled', async () => {
  api.previewSpeech.mockRejectedValueOnce(new Error('Gemini quota or rate limit reached. Try again in a minute.'))
  await render()
  await click(byLabel('Test Puck'))
  const alert = container.querySelector('[role="alert"]')
  expect(alert.textContent).toContain('quota')
  expect(byLabel('Test Puck')).not.toBeNull()
  audios.length = 0
  global.Audio = jest.fn(() => { const a = { play: jest.fn().mockRejectedValue(new Error('NotAllowedError')), pause: jest.fn() }; audios.push(a); return a })
  await click(byLabel('Test Kore'))
  expect(container.querySelector('[role="alert"]').textContent).toContain('NotAllowedError')
})

test('without a Gemini key the panel explains the Edge fallback and disables Test', async () => {
  api.getSpeechOptions.mockResolvedValue({ ...OPTIONS, gemini: { ...OPTIONS.gemini, has_api_key: false } })
  await render()
  const notice = container.querySelector('[data-testid="no-gemini-key"]')
  expect(notice.textContent).toMatch(/No Gemini API key/)
  expect(notice.textContent).toMatch(/Edge/)
  expect(byLabel('Test Puck').disabled).toBe(true)
  const top = [...container.querySelectorAll('button')].find((b) => b.textContent.includes('Test selected'))
  expect(top.disabled).toBe(true)
  await click(byLabel('Test Puck'))
  expect(api.previewSpeech).not.toHaveBeenCalled()
  // Edge needs no key: notice gone, Test enabled
  await click([...container.querySelectorAll('[role="radio"]')][1])
  expect(container.querySelector('[data-testid="no-gemini-key"]')).toBeNull()
  expect(byLabel('Test Edge voice').disabled).toBe(false)
})

test('with a key there is no missing-key notice', async () => {
  api.getSpeechOptions.mockResolvedValue({ ...OPTIONS, gemini: { ...OPTIONS.gemini, has_api_key: true } })
  await render()
  expect(container.querySelector('[data-testid="no-gemini-key"]')).toBeNull()
  expect(byLabel('Test Puck').disabled).toBe(false)
})

test('options load failure offers Retry', async () => {
  api.getSpeechOptions.mockRejectedValueOnce(new Error('Request failed'))
  await render()
  expect(container.querySelector('[role="alert"]').textContent).toContain('Request failed')
  await click([...container.querySelectorAll('button')].find((b) => b.textContent.includes('Retry')))
  expect(api.getSpeechOptions).toHaveBeenCalledTimes(2)
  expect(byLabel('Use voice Fola')).not.toBeNull()
})

test('unmounting stops any running preview', async () => {
  await render()
  await click(byLabel('Test Puck'))
  act(() => root.unmount())
  expect(audios[0].pause).toHaveBeenCalled()
  root = createRoot(container)
})
