import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import useLiveSession from './useLiveSession'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let api, container, root, contexts, sockets, nodes, streams, amp, media
const originals = {}

const makeStream = label => {
  const track = { label, stop: jest.fn() }
  const stream = { track, getAudioTracks: () => [track], getTracks: () => [track] }
  streams.push(stream)
  return stream
}
const fakeSource = () => ({ connect: jest.fn(), disconnect: jest.fn() })

function Probe() { api = useLiveSession(); return null }

beforeEach(() => {
  jest.useFakeTimers()
  contexts = []; sockets = []; nodes = []; streams = []; amp = 0
  delete window.__TAURI_INTERNALS__
  delete window.__TAURI__
  delete window.__AIDEN_DESKTOP__
  delete window.__AIDEN_API_ORIGIN__
  delete window.__AIDEN_WS_ORIGIN__
  delete window.__AIDEN_ORIGIN_RESOLVED__
  media = {
    getUserMedia: jest.fn(async () => makeStream('Microphone (Realtek Audio)')),
    enumerateDevices: jest.fn(async () => []),
  }
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: media })
  originals.AudioContext = window.AudioContext
  originals.AudioWorkletNode = global.AudioWorkletNode
  originals.WebSocket = global.WebSocket
  window.AudioContext = class {
    constructor() {
      this.state = 'running'
      this.audioWorklet = { addModule: jest.fn(async () => {}) }
      this.destination = {}
      this.resume = jest.fn(async () => { this.state = 'running' })
      this.close = jest.fn(async () => {})
      this.sources = []
      contexts.push(this)
    }
    createMediaStreamSource() { const s = fakeSource(); this.sources.push(s); return s }
    createAnalyser() { return { fftSize: 512, connect: jest.fn(), getByteTimeDomainData: data => data.fill(128 + amp) } }
    createGain() { return { connect: jest.fn() } }
  }
  global.AudioWorkletNode = class { constructor() { this.port = {}; this.disconnect = jest.fn(); nodes.push(this) } }
  global.WebSocket = class {
    static OPEN = 1
    constructor(url) { this.url = url; this.readyState = 1; this.send = jest.fn(); this.close = jest.fn(); sockets.push(this) }
  }
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
  act(() => root.render(<Probe />))
})
afterEach(() => {
  act(() => root.unmount()); container.remove()
  jest.useRealTimers()
  window.AudioContext = originals.AudioContext
  global.AudioWorkletNode = originals.AudioWorkletNode
  global.WebSocket = originals.WebSocket
  delete navigator.mediaDevices
  delete window.__TAURI_INTERNALS__
  delete window.__TAURI__
  delete window.__AIDEN_DESKTOP__
  delete window.__AIDEN_API_ORIGIN__
  delete window.__AIDEN_WS_ORIGIN__
  delete window.__AIDEN_ORIGIN_RESOLVED__
})

const begin = (options = {}) => act(async () => { await api.start({ model: 'm', voice: 'v', ...options }) })
const advance = ms => act(async () => { jest.advanceTimersByTime(ms) })
const frame = () => act(() => { nodes[nodes.length - 1].port.onmessage({ data: new ArrayBuffer(4) }) })
const serverSays = message => act(() => { sockets[sockets.length - 1].onmessage({ data: JSON.stringify(message) }) })

test('opens the chosen input with an exact deviceId', async () => {
  await begin({ deviceId: 'abc123' })
  expect(media.getUserMedia).toHaveBeenCalledTimes(1)
  expect(media.getUserMedia.mock.calls[0][0].audio.deviceId).toEqual({ exact: 'abc123' })
  expect(api.micInfo).toEqual({ deviceId: 'abc123', label: 'Microphone (Realtek Audio)', virtual: false })
})

test('with no choice there is no deviceId constraint', async () => {
  await begin()
  expect(media.getUserMedia.mock.calls[0][0].audio.deviceId).toBeUndefined()
})

test('an OverconstrainedError retries once with the smart default', async () => {
  media.getUserMedia.mockRejectedValueOnce(Object.assign(new Error('gone'), { name: 'OverconstrainedError' }))
  media.enumerateDevices.mockResolvedValue([
    { kind: 'audioinput', deviceId: 'default', label: 'Default - Microphone (Realtek Audio)', groupId: 'g1' },
    { kind: 'audioinput', deviceId: 'r1', label: 'Microphone (Realtek Audio)', groupId: 'g1' },
  ])
  await begin({ deviceId: 'stale' })
  expect(media.getUserMedia).toHaveBeenCalledTimes(2)
  expect(media.getUserMedia.mock.calls[1][0].audio.deviceId).toEqual({ exact: 'default' })
  expect(api.status).toBe('connecting')
})

test('a NotFoundError with nothing to fall back to retries without a deviceId; other errors do not retry', async () => {
  media.getUserMedia.mockRejectedValueOnce(Object.assign(new Error('gone'), { name: 'NotFoundError' }))
  await begin({ deviceId: 'stale' })
  expect(media.getUserMedia).toHaveBeenCalledTimes(2)
  expect(media.getUserMedia.mock.calls[1][0].audio.deviceId).toBeUndefined()
  sockets.forEach(s => { s.readyState = 3 })
  await act(async () => { api.stop() })

  media.getUserMedia.mockClear()
  media.getUserMedia.mockRejectedValueOnce(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
  await begin({ deviceId: 'x' })
  expect(media.getUserMedia).toHaveBeenCalledTimes(1)
  expect(api.error).toBe('Microphone permission was denied.')
})

test('a suspended capture context is resumed before the worklet is used', async () => {
  const Base = window.AudioContext
  window.AudioContext = class extends Base { constructor() { super(); this.state = 'suspended' } }
  await begin()
  expect(contexts[0].resume).toHaveBeenCalled()
  expect(contexts[0].state).toBe('running')
})

test('a quiet real mic with frames flowing gets a gentle hint that clears when sound is heard', async () => {
  await begin()
  frame()
  await advance(6200)
  expect(api.micWarning).toContain("hasn't heard you yet")
  expect(api.warning).toBe('')
  await advance(4000)
  frame()
  expect(api.micWarning).toContain('Still no sound')
  amp = 40
  await advance(300)
  expect(api.micWarning).toBe('')
  amp = 0
  await advance(15000)
  expect(api.micWarning).toBe('')
})

test('no frames at all warns that nothing is being captured', async () => {
  await begin()
  await advance(6200)
  expect(api.micWarning).toContain('No microphone audio is being captured')
})

test('a virtual device is called out in plain words', async () => {
  media.getUserMedia.mockResolvedValueOnce(makeStream('Microphone (Steam Streaming Microphone)'))
  await begin()
  frame()
  await advance(6200)
  expect(api.micInfo.virtual).toBe(true)
  expect(api.micWarning).toContain('virtual device')
})

test('the watchdog stays quiet while muted and starts counting again after unmute', async () => {
  await begin()
  act(() => api.setMuted(true))
  await advance(20000)
  expect(api.micWarning).toBe('')
  act(() => api.setMuted(false))
  frame()
  await advance(3000)
  expect(api.micWarning).toBe('')
  await advance(3500)
  expect(api.micWarning).toContain("hasn't heard you yet")
})

test('client mic warnings and server warnings live in separate state', async () => {
  await begin()
  frame()
  serverSays({ type: 'warning', message: 'Two minutes left.' })
  await advance(6200)
  expect(api.warning).toBe('Two minutes left.')
  expect(api.micWarning).not.toBe('')
  amp = 40
  await advance(300)
  expect(api.micWarning).toBe('')
  expect(api.warning).toBe('Two minutes left.')
})

test('switching microphone mid-session keeps the Gemini socket and clears the warning', async () => {
  await begin({ deviceId: 'a' })
  const ws = sockets[0]
  const oldStream = streams[0]
  const oldSource = contexts[0].sources[0]
  await advance(6200)
  expect(api.micWarning).not.toBe('')
  media.getUserMedia.mockResolvedValueOnce(makeStream('Headset Mic'))
  let ok
  await act(async () => { ok = await api.switchMic('b') })
  expect(ok).toBe(true)
  expect(media.getUserMedia.mock.calls[1][0].audio.deviceId).toEqual({ exact: 'b' })
  expect(oldStream.track.stop).toHaveBeenCalled()
  expect(oldSource.disconnect).toHaveBeenCalled()
  const next = contexts[0].sources[1]
  expect(next.connect).toHaveBeenCalledTimes(2) // analyser and worklet
  expect(contexts).toHaveLength(2) // capture + playback: no new context
  expect(ws.close).not.toHaveBeenCalled()
  expect(api.micInfo).toEqual({ deviceId: 'b', label: 'Headset Mic', virtual: false })
  expect(api.micWarning).toBe('')
  frame()
  expect(ws.send).toHaveBeenCalledWith(expect.any(ArrayBuffer))
})

test('a failed switch keeps the old microphone and says so', async () => {
  await begin({ deviceId: 'a' })
  const oldStream = streams[0]
  media.getUserMedia.mockRejectedValueOnce(Object.assign(new Error('gone'), { name: 'NotFoundError' }))
  let ok
  await act(async () => { ok = await api.switchMic('b') })
  expect(ok).toBe(false)
  expect(media.getUserMedia).toHaveBeenCalledTimes(2) // no fallback retry when switching
  expect(oldStream.track.stop).not.toHaveBeenCalled()
  expect(api.micWarning).toContain('still using the previous one')
})

test('ending a session releases the mic and clears every timer', async () => {
  await begin()
  const ctx = contexts[0]
  expect(jest.getTimerCount()).toBeGreaterThan(0)
  sockets[0].readyState = 3
  await act(async () => { api.stop() })
  expect(streams[0].track.stop).toHaveBeenCalled()
  expect(ctx.close).toHaveBeenCalled()
  expect(jest.getTimerCount()).toBe(0)
})

test('unmounting mid-session clears every timer', async () => {
  await begin()
  act(() => root.unmount())
  expect(jest.getTimerCount()).toBe(0)
  root = createRoot(container)
})

test('restarting soon after an early end does not inherit the old session watchdog', async () => {
  await begin()
  await advance(2000)
  sockets[0].readyState = 3
  await act(async () => { api.stop() })
  await begin()
  frame()
  await advance(5000) // the old session would have fired at +4 s
  expect(api.micWarning).toBe('')
  await advance(1500)
  expect(api.micWarning).toContain("hasn't heard you yet")
  expect(api.micWarning).not.toContain('No microphone audio')
})

test('desktop mode resolves custom API_PORT before opening the Live WebSocket', async () => {
  const invoke = jest.fn().mockResolvedValue({
    http_origin: 'http://127.0.0.1:5055',
    ws_origin: 'ws://127.0.0.1:5055',
    port: 5055,
  })
  window.__TAURI_INTERNALS__ = { invoke }

  await begin()

  expect(invoke).toHaveBeenCalledWith('desktop_get_backend_origin', {})
  expect(sockets).toHaveLength(1)
  expect(sockets[0].url).toBe('ws://127.0.0.1:5055/api/v1/live/ws')
})
