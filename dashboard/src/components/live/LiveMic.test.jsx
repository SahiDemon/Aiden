import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import LivePage from './LivePage'
import api from '../../lib/api'
import useLiveSession, { micSupported } from '../../hooks/useLiveSession'

jest.mock('../../lib/api', () => ({ getLiveStatus: jest.fn() }))
jest.mock('../../hooks/useLiveSession', () => ({
  __esModule: true,
  default: jest.fn(),
  micSupported: jest.fn(),
  endReasonText: reason => `ended:${reason}`,
}))
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const STATUS = {
  enabled: true, configured: true, active: false, model: 'm-flash',
  models: [{ id: 'm-flash', label: 'Flash' }], voice: 'Puck', voices: [{ name: 'Puck', note: 'Upbeat' }],
  limits: { max_session_minutes: 15, idle_timeout_seconds: 60 }, pricing: {}, budget: { day_limit_usd: 2, day_spent_usd: 0 },
}
const input = (deviceId, label, groupId = deviceId) => ({ kind: 'audioinput', deviceId, label, groupId })
const STEAM_BOX = [
  input('default', 'Default - Microphone (Steam Streaming Microphone)', 'steam'),
  input('steam1', 'Microphone (Steam Streaming Microphone)', 'steam'),
  input('rt1', 'Microphone (Realtek Audio)', 'rt'),
]
const session = (over = {}) => ({
  status: 'idle', live: false, captions: [], tools: [], confirm: null, usage: null, elapsed: 0, maxSeconds: 0,
  muted: false, error: '', warning: '', micWarning: '', micInfo: null, endedReason: '', info: {}, levelsRef: { current: { input: 0, output: 0 } },
  start: jest.fn(), stop: jest.fn(), setMuted: jest.fn(), respond: jest.fn(), sendText: jest.fn(), reset: jest.fn(),
  switchMic: jest.fn(async () => true), ...over,
})

let container, root, media, listeners, streams, contexts
const flush = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
const mount = async over => {
  const hook = session(over)
  useLiveSession.mockReturnValue(hook)
  api.getLiveStatus.mockResolvedValue(STATUS)
  await act(async () => root.render(<LivePage />))
  await flush()
  return hook
}
const button = label => Array.from(container.querySelectorAll('button')).find(b => (b.getAttribute('aria-label') || b.textContent).trim().startsWith(label))
const select = () => container.querySelector('#lv-mic-select')
const choose = value => act(async () => {
  const el = select()
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, value)
  el.dispatchEvent(new Event('change', { bubbles: true }))
})

beforeEach(() => {
  window.localStorage.clear()
  streams = []; contexts = []; listeners = {}
  media = {
    enumerateDevices: jest.fn(async () => STEAM_BOX),
    getUserMedia: jest.fn(async () => {
      const track = { label: 'Microphone (Realtek Audio)', stop: jest.fn() }
      const stream = { track, getTracks: () => [track], getAudioTracks: () => [track] }
      streams.push(stream)
      return stream
    }),
    addEventListener: jest.fn((name, fn) => { listeners[name] = fn }),
    removeEventListener: jest.fn((name, fn) => { if (listeners[name] === fn) delete listeners[name] }),
  }
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: media })
  window.AudioContext = class {
    constructor() { this.close = jest.fn(async () => {}); contexts.push(this) }
    createMediaStreamSource() { return { connect: jest.fn(), disconnect: jest.fn() } }
    createAnalyser() { return { fftSize: 512, getByteTimeDomainData: data => data.fill(150) } }
  }
  jest.clearAllMocks(); micSupported.mockReturnValue(true)
  HTMLCanvasElement.prototype.getContext = jest.fn(() => new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {} })), set: (t, k, v) => { t[k] = v; return true } }))
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
})
afterEach(() => { act(() => root.unmount()); container.remove(); delete navigator.mediaDevices; delete window.AudioContext })

test('a virtual Windows default is skipped, explained, and used for Go live', async () => {
  const hook = await mount()
  expect(select().value).toBe('rt1')
  expect(container.querySelector('.lv-mic-note').textContent).toContain('virtual device (Microphone (Steam Streaming Microphone)), so Aiden picked Microphone (Realtek Audio)')
  expect(container.querySelector('.lv-mic-note').getAttribute('aria-live')).toBe('polite')
  expect(Array.from(select().options).map(o => o.textContent)).toContain('System default (Microphone (Steam Streaming Microphone)) (virtual)')
  expect(select().labels[0].textContent).toBe('Microphone')
  act(() => button('Go live').click())
  expect(hook.start).toHaveBeenCalledWith(expect.objectContaining({ deviceId: 'rt1' }))
})

test('choosing a device saves it, drops the note, and survives a reload', async () => {
  await mount()
  await choose('default')
  expect(JSON.parse(window.localStorage.getItem('aiden.live.mic'))).toEqual({ deviceId: 'default', label: 'System default (Microphone (Steam Streaming Microphone))' })
  expect(container.querySelector('.lv-mic-note').textContent).toBe('')
  act(() => root.unmount()); root = createRoot(container)
  const hook = await mount()
  expect(select().value).toBe('default')
  act(() => button('Go live').click())
  expect(hook.start).toHaveBeenCalledWith(expect.objectContaining({ deviceId: 'default' }))
})

test('a saved device that is gone falls back to the smart default and says so', async () => {
  window.localStorage.setItem('aiden.live.mic', JSON.stringify({ deviceId: 'unplugged', label: 'USB Mic' }))
  await mount()
  expect(select().value).toBe('rt1')
  expect(container.querySelector('.lv-mic-note').textContent).toContain('USB Mic')
})

test('without permission names are hidden: shows Default microphone and an Allow button that releases its stream', async () => {
  media.enumerateDevices.mockResolvedValueOnce([{ kind: 'audioinput', deviceId: '', label: '' }])
  await mount()
  expect(Array.from(select().options).map(o => o.textContent)).toEqual(['Default microphone'])
  await act(async () => button('Allow microphone to see devices').click())
  await flush()
  expect(media.getUserMedia).toHaveBeenCalledWith({ audio: true })
  expect(streams[0].track.stop).toHaveBeenCalled()
  expect(select().value).toBe('rt1')
  expect(button('Allow microphone to see devices')).toBeUndefined()
})

test('devicechange re-lists the inputs', async () => {
  await mount()
  media.enumerateDevices.mockResolvedValue([...STEAM_BOX, input('usb', 'USB Microphone')])
  await act(async () => { listeners.devicechange() })
  await flush()
  expect(Array.from(select().options).map(o => o.textContent)).toContain('USB Microphone')
})

test('Test mic opens the chosen input, shows a level, and releases on Stop, device change and Go live', async () => {
  const hook = await mount()
  await act(async () => button('Test mic').click())
  await flush()
  expect(media.getUserMedia.mock.calls.pop()[0].audio.deviceId).toEqual({ exact: 'rt1' })
  expect(container.textContent).toContain('Say something')
  expect(container.querySelector('[role="meter"]')).not.toBeNull()
  await act(async () => button('Stop test').click())
  expect(streams[0].track.stop).toHaveBeenCalled()
  expect(contexts[0].close).toHaveBeenCalled()
  expect(container.querySelector('[role="meter"]')).toBeNull()

  await act(async () => button('Test mic').click())
  await flush()
  await choose('default') // old stream released, new one opened for the new device
  await flush()
  expect(streams[1].track.stop).toHaveBeenCalled()
  expect(streams).toHaveLength(3)
  expect(media.getUserMedia.mock.calls.pop()[0].audio.deviceId).toEqual({ exact: 'default' })

  act(() => button('Go live').click())
  expect(streams[2].track.stop).toHaveBeenCalled()
  expect(hook.start).toHaveBeenCalled()
})

test('leaving the page releases the test stream', async () => {
  await mount()
  await act(async () => button('Test mic').click())
  await flush()
  act(() => root.unmount())
  expect(streams[0].track.stop).toHaveBeenCalled()
  expect(contexts[0].close).toHaveBeenCalled()
  root = createRoot(container)
})

test('while live the dock offers a mic switcher that swaps the source and saves the choice', async () => {
  const hook = await mount({ status: 'listening', micInfo: { deviceId: 'rt1', label: 'Microphone (Realtek Audio)', virtual: false } })
  const trigger = button('Microphone: Microphone (Realtek Audio). Switch microphone')
  expect(trigger.getAttribute('aria-haspopup')).toBe('menu')
  act(() => trigger.click())
  const items = Array.from(container.querySelectorAll('[role="menuitemradio"]'))
  expect(items.map(i => i.getAttribute('aria-checked'))).toEqual(['true', 'false'])
  const other = items.find(i => i.textContent.includes('System default'))
  await act(async () => other.click())
  expect(hook.switchMic).toHaveBeenCalledWith('default')
  expect(JSON.parse(window.localStorage.getItem('aiden.live.mic')).deviceId).toBe('default')
})

test('Escape closes the mic menu without ending the session', async () => {
  const hook = await mount({ status: 'listening', micInfo: { deviceId: 'rt1', label: 'Microphone (Realtek Audio)', virtual: false } })
  act(() => button('Microphone:').click())
  expect(container.querySelector('[role="menu"]')).not.toBeNull()
  act(() => { document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })) })
  expect(container.querySelector('[role="menu"]')).toBeNull()
  expect(hook.stop).not.toHaveBeenCalled()
})

test('the silent-mic warning offers Switch microphone listing real inputs first and not the current one', async () => {
  const hook = await mount({ status: 'listening', micWarning: '"Steam" is a virtual device and usually carries no sound.', micInfo: { deviceId: 'default', label: 'Microphone (Steam Streaming Microphone)', virtual: true } })
  expect(container.querySelector('.lv-mic-alerts').getAttribute('aria-live')).toBe('polite')
  expect(container.querySelector('.lv-mic-warning').textContent).toContain('virtual device')
  act(() => button('Switch microphone').click())
  const names = Array.from(container.querySelectorAll('.lv-mic-warning [role="menuitemradio"] .lv-micsw-name')).map(n => n.textContent)
  expect(names).toEqual(['Microphone (Realtek Audio)'])
  await act(async () => container.querySelector('.lv-mic-warning [role="menuitemradio"]').click())
  expect(hook.switchMic).toHaveBeenCalledWith('rt1')
})
