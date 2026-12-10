import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import useWebSocket from './useWebSocket'
globalThis.IS_REACT_ACT_ENVIRONMENT = true
let state, socket, sockets, container, root, audios
const OriginalAudio = global.Audio
const OriginalSocket = global.WebSocket
function Probe({ url = 'ws://test' }) { state = useWebSocket(url); return null }
function DefaultProbe() { state = useWebSocket(); return null }
beforeEach(() => {
  audios = []
  sockets = []
  delete window.__TAURI_INTERNALS__
  delete window.__TAURI__
  delete window.__AIDEN_DESKTOP__
  delete window.__AIDEN_API_ORIGIN__
  delete window.__AIDEN_WS_ORIGIN__
  delete window.__AIDEN_ORIGIN_RESOLVED__
  global.WebSocket = class {
    static OPEN = 1
    constructor(url) {
      this.url = url
      this.readyState = 1
      this.close = jest.fn()
      socket = this
      sockets.push(this)
    }
    send = jest.fn()
  }
  global.Audio = class { constructor(uri) { this.src = uri; this.paused = true; this.play = jest.fn(() => Promise.reject(new DOMException('Autoplay blocked', 'NotAllowedError'))); this.pause = jest.fn(); audios.push(this) } }
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
  act(() => root.render(<Probe />))
})
afterEach(() => {
  act(() => root.unmount())
  container.remove()
  global.Audio = OriginalAudio
  global.WebSocket = OriginalSocket
  delete window.__TAURI_INTERNALS__
  delete window.__TAURI__
  delete window.__AIDEN_DESKTOP__
  delete window.__AIDEN_API_ORIGIN__
  delete window.__AIDEN_WS_ORIGIN__
  delete window.__AIDEN_ORIGIN_RESOLVED__
})
const receive = async uri => act(async () => { socket.onmessage({ data: JSON.stringify({ type: 'tts_audio', data: { audio_uri: uri } }) }) })
test('blocked phone audio can be retried and replies play in sequence', async () => {
  await receive('reply-1'); expect(state.audioBlocked).toBe(true)
  await receive('reply-2'); expect(audios).toHaveLength(1)
  audios[0].play.mockImplementation(() => { audios[0].paused = false; audios[0].onplaying(); return Promise.resolve() })
  await act(async () => state.resumeAudio())
  expect(state.audioBlocked).toBe(false); expect(state.voiceActivity.status).toBe('speaking')
  act(() => audios[0].onended())
  await act(async () => {})
  expect(audios).toHaveLength(1); expect(audios[0].src).toBe('reply-2')
})
test('muting clears queued audio and prevents new playback on this device', async () => {
  await receive('reply-1'); await receive('reply-2')
  act(() => state.toggleAudio())
  expect(audios[0].pause).toHaveBeenCalled(); expect(state.audioEnabled).toBe(false); expect(state.audioBlocked).toBe(false)
  await receive('reply-3'); expect(audios).toHaveLength(1)
})

test('microphone gesture enables the same browser player used for subsequent replies', async () => {
  const MockAudio = global.Audio
  global.Audio = class extends MockAudio {
    constructor(uri) {
      super(uri)
      this.play.mockImplementation(() => { this.paused = false; this.onplaying?.(); return Promise.resolve() })
    }
  }
  act(() => state.unlockAudio())
  const player = audios[0]
  await act(async () => {})
  await receive('reply-1')
  expect(audios).toHaveLength(1)
  expect(player.src).toBe('reply-1')
  expect(state.voiceActivity.status).toBe('speaking')
  act(() => player.onended())
  await receive('reply-2')
  expect(audios).toHaveLength(1)
  expect(player.src).toBe('reply-2')
})

test('unsupported reply audio shows an error instead of silently finishing', async () => {
  await receive('broken-reply')
  act(() => audios[0].onerror())
  expect(state.audioError).toContain('Could not play the voice reply')
  expect(state.audioBlocked).toBe(false)
  expect(state.voiceActivity.status).toBe('idle')
})

test('browser playback reports its real audio clock and stops reporting when muted', async () => {
  jest.useFakeTimers()
  try {
    await act(async () => socket.onmessage({ data: JSON.stringify({ type: 'tts_audio', data: {
      audio_uri: 'voice-reply', source: 'web', speech_id: 'turn1',
    } }) }))
    audios[0].play.mockImplementation(() => { audios[0].paused = false; audios[0].onplaying(); return Promise.resolve() })
    await act(async () => state.resumeAudio())
    audios[0].currentTime = .65
    act(() => jest.advanceTimersByTime(50))
    const events = socket.send.mock.calls.map(([message]) => JSON.parse(message))
    expect(events).toContainEqual({ type: 'tts_playback', data: { speech_id: 'turn1', state: 'progress', position: .65 } })
    act(() => state.toggleAudio())
    expect(JSON.parse(socket.send.mock.calls.at(-1)[0]).data.state).toBe('ended')
    const count = socket.send.mock.calls.length
    act(() => jest.advanceTimersByTime(250))
    expect(socket.send.mock.calls.length).toBe(count)
  } finally { jest.useRealTimers() }
})

test('desktop mode waits for custom API_PORT origin without attempting a dead port 5000 socket', async () => {
  act(() => root.unmount())
  sockets = []

  let resolveOrigin
  const invoke = jest.fn(() => new Promise((resolve) => { resolveOrigin = resolve }))
  window.__TAURI_INTERNALS__ = { invoke }

  root = createRoot(container)
  act(() => root.render(<DefaultProbe />))

  expect(invoke).toHaveBeenCalledWith('desktop_get_backend_origin', {})
  expect(sockets).toHaveLength(0)

  await act(async () => {
    resolveOrigin({
      http_origin: 'http://127.0.0.1:5055',
      ws_origin: 'ws://127.0.0.1:5055',
      port: 5055,
    })
  })

  expect(sockets).toHaveLength(1)
  expect(sockets[0].url).toBe('ws://127.0.0.1:5055/api/v1/ws')

  // Rebinds cleanly if backend restarts on a new port
  await act(async () => {
    window.dispatchEvent(new CustomEvent('aiden-desktop', {
      detail: {
        type: 'backend-origin-ready',
        http_origin: 'http://127.0.0.1:6123',
        ws_origin: 'ws://127.0.0.1:6123',
        port: 6123,
      },
    }))
  })

  expect(sockets[0].close).toHaveBeenCalled()
  expect(sockets).toHaveLength(2)
  expect(sockets[1].url).toBe('ws://127.0.0.1:6123/api/v1/ws')

  // Same-port engine restart immediately reconnects without waiting out backoff
  await act(async () => {
    sockets[1].onclose()
    window.dispatchEvent(new CustomEvent('aiden-desktop', {
      detail: {
        type: 'backend-origin-ready',
        http_origin: 'http://127.0.0.1:6123',
        ws_origin: 'ws://127.0.0.1:6123',
        port: 6123,
        reason: 'restart',
      },
    }))
  })

  expect(sockets).toHaveLength(3)
  expect(sockets[2].url).toBe('ws://127.0.0.1:6123/api/v1/ws')
})

test('desktop mode falls back to default port 5000 if origin lookup fails and does not loop IPC', async () => {
  act(() => root.unmount())
  sockets = []

  const invoke = jest.fn(() => Promise.reject(new Error('IPC unavailable')))
  window.__TAURI_INTERNALS__ = { invoke }

  root = createRoot(container)
  await act(async () => {
    root.render(<DefaultProbe />)
    await Promise.resolve()
    await Promise.resolve()
  })

  expect(sockets).toHaveLength(1)
  expect(sockets[0].url).toBe('ws://127.0.0.1:5000/api/v1/ws')
  expect(window.__AIDEN_ORIGIN_RESOLVED__).toBe(true)
  expect(invoke).toHaveBeenCalledTimes(1)
})

test('desktop mode never plays tts_audio inside WebView2 to prevent double voices', async () => {
  act(() => root.unmount())
  sockets = []
  audios = []

  window.__TAURI_INTERNALS__ = {
    invoke: jest.fn(() => Promise.resolve({
      http_origin: 'http://127.0.0.1:5000',
      ws_origin: 'ws://127.0.0.1:5000',
      port: 5000,
    })),
  }

  root = createRoot(container)
  await act(async () => {
    root.render(<DefaultProbe />)
    await Promise.resolve()
    await Promise.resolve()
  })

  expect(state.audioEnabled).toBe(false)
  act(() => {
    sockets[0].onmessage({
      data: JSON.stringify({
        type: 'tts_audio',
        data: { audio_uri: 'data:audio/wav;base64,AAAA', source: 'local', speech_id: 's1' },
      }),
    })
  })
  expect(audios).toHaveLength(0)
})
