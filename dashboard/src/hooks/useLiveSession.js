import { useCallback, useEffect, useRef, useState } from 'react'
import { isVirtualMic, measureLevel, openMicStream } from './micDevices'
import { backendWsOrigin, ensureBackendOrigin, isBackendOriginReady, isDesktopApp } from '../lib/desktop'

/**
 * Aiden Live: realtime two-way voice through /api/v1/live/ws.
 * Mic -> AudioWorklet (16 kHz PCM16) -> backend -> Gemini Live -> 24 kHz PCM16 -> scheduled playback.
 * Status: idle | preparing | connecting | listening | thinking | speaking | reconnecting | ended | error
 * `levelsRef.current` ({ input, output }, 0..1) is updated every animation frame for canvas drawing
 * without re-rendering React.
 */
export const liveWsUrl = () => `${backendWsOrigin()}/api/v1/live/ws`

const END_REASONS = {
  user: 'You ended the session.',
  idle: 'Ended after a quiet stretch.',
  time_limit: 'Reached the session time limit.',
  budget: "Today's Live budget is used up.",
  disconnected: 'The connection closed.',
  connection_lost: 'The connection to Gemini was lost.',
  error: 'Something went wrong.',
}
export const endReasonText = reason => END_REASONS[reason] || 'The session ended.'

// Input level (0..1, see measureLevel) above which the mic counts as "hearing something".
export const HEARD_LEVEL = 0.02
// How long a live mic may stay silent before the first hint, and before the hint gets firmer.
export const SILENCE_HINT_MS = 6000
export const SILENCE_FIRM_MS = 10000

export function micSupported() {
  return typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia && typeof AudioWorkletNode !== 'undefined'
}

export default function useLiveSession() {
  const [status, setStatus] = useState('idle')
  const [captions, setCaptions] = useState([])
  const [tools, setTools] = useState([])
  const [confirm, setConfirm] = useState(null)
  const [usage, setUsage] = useState(null)
  const [elapsed, setElapsed] = useState(0)
  const [maxSeconds, setMaxSeconds] = useState(0)
  const [muted, setMutedState] = useState(false)
  const [error, setError] = useState('')
  const [warning, setWarning] = useState('') // server-side notices (time/budget)
  const [micWarning, setMicWarningState] = useState('') // client-side mic watchdog; never shares state with `warning`
  const [micInfo, setMicInfo] = useState(null) // { deviceId, label, virtual } of the open input
  const [endedReason, setEndedReason] = useState('')
  const [info, setInfo] = useState({ model: '', voice: '' })

  const levelsRef = useRef({ input: 0, output: 0 })
  const wsRef = useRef(null)
  const micRef = useRef(null) // { stream, ctx, node, analyser }
  const playRef = useRef(null) // { ctx, analyser, next, sources:Set }
  const mutedRef = useRef(false)
  const startedAtRef = useRef(0)
  const rafRef = useRef(0)
  const tickRef = useRef(0)
  const activeRef = useRef(false)
  const idRef = useRef(0)
  const sessionRef = useRef(0) // bumped on every start/teardown so stale timers can tell they are stale
  const watchRef = useRef(0) // mic watchdog interval
  const watchState = useRef({ since: 0, frames: 0, heard: false })
  const framesRef = useRef(0)
  const micWarnRef = useRef('')

  const stopLevels = () => { cancelAnimationFrame(rafRef.current); levelsRef.current = { input: 0, output: 0 } }

  const measure = measureLevel

  const startLevels = () => {
    const loop = () => {
      const smooth = (prev, next) => (next > prev ? prev + (next - prev) * 0.6 : prev + (next - prev) * 0.15)
      levelsRef.current = {
        input: smooth(levelsRef.current.input, mutedRef.current ? 0 : measure(micRef.current?.analyser)),
        output: smooth(levelsRef.current.output, measure(playRef.current?.analyser)),
      }
      rafRef.current = requestAnimationFrame(loop)
    }
    rafRef.current = requestAnimationFrame(loop)
  }

  const showMicWarning = text => {
    if (micWarnRef.current === text) return
    micWarnRef.current = text
    setMicWarningState(text)
  }
  const clearWatch = () => { clearInterval(watchRef.current); watchRef.current = 0 }
  const resetWatch = () => {
    watchState.current = { since: Date.now(), frames: framesRef.current, heard: false }
    showMicWarning('')
  }
  // One interval per session, owned by refs and cleared in teardown. It warns when no frames flow, the input is
  // a virtual device, or the level stays ~0 (gently), and it clears the warning the moment sound is heard.
  const armWatch = session => {
    clearWatch()
    resetWatch()
    watchRef.current = setInterval(() => {
      const mic = micRef.current
      if (session !== sessionRef.current || !activeRef.current || !mic) { clearWatch(); return }
      const w = watchState.current
      const now = Date.now()
      if (mutedRef.current) { w.since = now; w.frames = framesRef.current; showMicWarning(''); return }
      if (mic.ctx.state === 'suspended') mic.ctx.resume().catch(() => {})
      if (measureLevel(mic.analyser) > HEARD_LEVEL) { w.heard = true; showMicWarning(''); return }
      if (w.heard) return
      const waited = now - w.since
      if (waited < SILENCE_HINT_MS) return
      const label = mic.label || 'default microphone'
      if (framesRef.current <= w.frames) {
        showMicWarning(`No microphone audio is being captured from "${label}". Check the browser's microphone permission and the selected input device, then try again.`)
      } else if (mic.virtual) {
        showMicWarning(`"${label}" is a virtual device and usually carries no sound. Switch to your real microphone.`)
      } else if (waited < SILENCE_FIRM_MS) {
        showMicWarning("Aiden hasn't heard you yet. Go ahead and speak.")
      } else {
        showMicWarning(`Still no sound from "${label}". If you are speaking, check that it's the right input and isn't muted in Windows or the browser.`)
      }
    }, 200)
  }

  const flushPlayback = () => {
    const play = playRef.current
    if (!play) return
    play.sources.forEach(source => { try { source.stop() } catch { /* already finished */ } })
    play.sources.clear()
    play.next = 0
  }

  const playChunk = useCallback(buffer => {
    const play = playRef.current
    if (!play) return
    const pcm = new Int16Array(buffer, 0, Math.floor(buffer.byteLength / 2))
    if (!pcm.length) return
    const audio = play.ctx.createBuffer(1, pcm.length, 24000)
    const channel = audio.getChannelData(0)
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768
    const source = play.ctx.createBufferSource()
    source.buffer = audio
    source.connect(play.gain)
    const startAt = Math.max(play.ctx.currentTime + 0.04, play.next)
    source.start(startAt)
    play.next = startAt + audio.duration
    play.sources.add(source)
    source.onended = () => play.sources.delete(source)
  }, [])

  const teardown = useCallback(() => {
    activeRef.current = false
    sessionRef.current += 1
    stopLevels()
    clearInterval(tickRef.current)
    clearInterval(watchRef.current); watchRef.current = 0
    flushPlayback()
    const mic = micRef.current
    if (mic) {
      try { mic.node.port.onmessage = null; mic.node.disconnect(); mic.source?.disconnect() } catch { /* closing */ }
      mic.stream.getTracks().forEach(track => track.stop())
      mic.ctx.close().catch(() => {})
    }
    micRef.current = null
    micWarnRef.current = ''
    setMicWarningState('')
    const play = playRef.current
    if (play) play.ctx.close().catch(() => {})
    playRef.current = null
    const ws = wsRef.current
    wsRef.current = null
    if (ws && ws.readyState <= WebSocket.OPEN) { ws.onclose = null; ws.onmessage = null; ws.close() }
  }, [])

  const handleMessage = useCallback(event => {
    if (typeof event.data !== 'string') { playChunk(event.data); return }
    let message
    try { message = JSON.parse(event.data) } catch { return }
    switch (message.type) {
      case 'state':
        setStatus(prev => (prev === 'ended' || prev === 'error' ? prev : message.state))
        break
      case 'ready':
        setInfo({ model: message.model, voice: message.voice })
        setMaxSeconds(message.max_seconds || 0)
        startedAtRef.current = Date.now()
        clearInterval(tickRef.current)
        tickRef.current = setInterval(() => setElapsed((Date.now() - startedAtRef.current) / 1000), 500)
        break
      case 'transcript':
        setCaptions(prev => {
          const last = prev[prev.length - 1]
          if (last && last.role === message.role && !last.final) {
            return [...prev.slice(0, -1), { ...last, text: last.text + message.text }]
          }
          return [...prev.slice(-39), { id: ++idRef.current, role: message.role, text: message.text, final: false }]
        })
        break
      case 'turn_complete':
        setCaptions(prev => prev.map(c => (c.final ? c : { ...c, final: true })))
        break
      case 'interrupted':
        flushPlayback()
        setCaptions(prev => prev.map(c => (c.role === 'assistant' && !c.final ? { ...c, final: true, interrupted: true } : c)))
        break
      case 'tool':
        setTools(prev => {
          const index = prev.findIndex(t => t.id === message.id)
          if (index >= 0) { const next = [...prev]; next[index] = { ...next[index], ...message }; return next }
          return [...prev.slice(-11), { ...message, at: Date.now() }]
        })
        break
      case 'confirm_request':
        setConfirm({ id: message.id, summary: message.summary, screenOnly: !!message.screen_only, expiresAt: Date.now() + (message.ttl || 30) * 1000, ttl: message.ttl || 30 })
        break
      case 'confirm_result':
        setConfirm(prev => (prev && prev.id === message.id ? null : prev))
        setTools(prev => prev.map(t => (t.status === 'needs_confirmation' ? { ...t, status: message.approved ? 'done' : 'cancelled' } : t)))
        break
      case 'usage':
        setUsage({ tokens: message.tokens, cost_usd: message.cost_usd, day_spent_usd: message.day_spent_usd, day_limit_usd: message.day_limit_usd })
        break
      case 'warning':
        setWarning(message.message || '')
        break
      case 'error':
        setError(message.message || 'Live hit a problem.')
        setStatus('error')
        break
      case 'ended':
        setEndedReason(message.reason || 'ended')
        if (message.usage) setUsage(prev => ({ ...prev, ...message.usage }))
        setStatus(prev => (prev === 'error' ? prev : 'ended'))
        teardown()
        break
      default:
    }
  }, [playChunk, teardown])

  const start = useCallback(async ({ model, voice, deviceId } = {}) => {
    if (activeRef.current) return
    activeRef.current = true
    const session = ++sessionRef.current
    framesRef.current = 0
    setError(''); setWarning(''); micWarnRef.current = ''; setMicWarningState(''); setEndedReason(''); setCaptions([]); setTools([]); setConfirm(null)
    setUsage(null); setElapsed(0); setMutedState(false); mutedRef.current = false
    setStatus('preparing')
    try {
      if (!micSupported()) throw new Error('This browser cannot capture the microphone here. Open Aiden over HTTPS or localhost.')
      const stream = await openMicStream(deviceId)
      if (session !== sessionRef.current) { stream.getTracks().forEach(track => track.stop()); return }
      const ctx = new (window.AudioContext || window.webkitAudioContext)()
      // Created after an `await` (the permission prompt), so the browser may start it suspended;
      // a suspended context never runs the worklet and no audio would ever be sent.
      if (ctx.state === 'suspended') { try { await ctx.resume() } catch { /* retried below */ } }
      await ctx.audioWorklet.addModule(`${process.env.PUBLIC_URL || ''}/live-worklet.js`)
      if (session !== sessionRef.current) { stream.getTracks().forEach(track => track.stop()); ctx.close().catch(() => {}); return }
      const source = ctx.createMediaStreamSource(stream)
      const node = new AudioWorkletNode(ctx, 'live-capture', { numberOfOutputs: 0 })
      const analyser = ctx.createAnalyser(); analyser.fftSize = 512
      source.connect(analyser)
      source.connect(node)
      const label = stream.getAudioTracks()[0]?.label || ''
      const virtual = isVirtualMic(label)
      micRef.current = { stream, ctx, node, analyser, source, deviceId: deviceId || '', label, virtual }
      setMicInfo({ deviceId: deviceId || '', label, virtual })

      const playCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 })
      const gain = playCtx.createGain()
      const playAnalyser = playCtx.createAnalyser(); playAnalyser.fftSize = 512
      gain.connect(playAnalyser); playAnalyser.connect(playCtx.destination)
      if (playCtx.state === 'suspended') {
        try { await playCtx.resume() } catch { /* the first chunk resumes it again */ }
      }
      // Stop/unmount may have run while resume() was pending: do not open a billed session behind it.
      if (session !== sessionRef.current || !activeRef.current) { playCtx.close().catch(() => {}); return }
      playRef.current = { ctx: playCtx, gain, analyser: playAnalyser, next: 0, sources: new Set() }

      setStatus('connecting')
      if (isDesktopApp() && !isBackendOriginReady()) {
        await ensureBackendOrigin()
        if (session !== sessionRef.current || !activeRef.current) return
      }
      const ws = new WebSocket(liveWsUrl())
      ws.binaryType = 'arraybuffer'
      wsRef.current = ws
      ws.onopen = () => ws.send(JSON.stringify({ type: 'start', model, voice }))
      ws.onmessage = handleMessage
      ws.onerror = () => { setError("Couldn't reach Aiden. Check your connection."); setStatus('error') }
      ws.onclose = () => {
        if (!activeRef.current) return
        setStatus(prev => (prev === 'ended' || prev === 'error' ? prev : 'ended'))
        setEndedReason(prev => prev || 'disconnected')
        teardown()
      }
      node.port.onmessage = ev => {
        if (mutedRef.current || ws.readyState !== WebSocket.OPEN) return
        framesRef.current += 1
        ws.send(ev.data)
      }
      startLevels()
      armWatch(session)
    } catch (err) {
      if (session !== sessionRef.current) return
      teardown()
      setError(err?.name === 'NotAllowedError' ? 'Microphone permission was denied.' : (err?.message || 'Could not start Live.'))
      setStatus('error')
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handleMessage, teardown])

  const stop = useCallback(() => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'stop' }))
      // The server replies with `ended`; fall back if it does not.
      const session = sessionRef.current
      setTimeout(() => { if (activeRef.current && session === sessionRef.current) { setEndedReason('user'); setStatus('ended'); teardown() } }, 1500)
    } else {
      setEndedReason('user'); setStatus('ended'); teardown()
    }
  }, [teardown])

  const setMuted = useCallback(value => {
    mutedRef.current = value
    setMutedState(value)
    const ws = wsRef.current
    if (value && ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'audio_end' }))
  }, [])

  // Swaps the capture source without touching the Gemini session: same context, worklet and analyser.
  const switchMic = useCallback(async deviceId => {
    const mic = micRef.current
    if (!mic || !activeRef.current) return false
    const session = sessionRef.current
    let stream
    try {
      stream = await openMicStream(deviceId, { fallback: false })
    } catch (err) {
      if (session === sessionRef.current) showMicWarning(err?.name === 'NotAllowedError' ? 'Microphone permission was denied.' : "Couldn't switch to that microphone. Aiden is still using the previous one.")
      return false
    }
    if (session !== sessionRef.current || micRef.current !== mic) { stream.getTracks().forEach(track => track.stop()); return false }
    const source = mic.ctx.createMediaStreamSource(stream)
    source.connect(mic.analyser)
    source.connect(mic.node)
    const old = { source: mic.source, stream: mic.stream }
    const label = stream.getAudioTracks()[0]?.label || ''
    Object.assign(mic, { stream, source, deviceId: deviceId || '', label, virtual: isVirtualMic(label) })
    try { old.source.disconnect() } catch { /* already gone */ }
    old.stream.getTracks().forEach(track => track.stop())
    setMicInfo({ deviceId: deviceId || '', label, virtual: mic.virtual })
    resetWatch()
    return true
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const respond = useCallback((id, approved) => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'confirm', id, approved }))
    setConfirm(null)
  }, [])

  const sendText = useCallback(text => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN && text.trim()) {
      ws.send(JSON.stringify({ type: 'text', text }))
      setCaptions(prev => [...prev.slice(-39), { id: ++idRef.current, role: 'user', text, final: true }])
    }
  }, [])

  const reset = useCallback(() => { setStatus('idle'); setError(''); setEndedReason(''); setWarning(''); micWarnRef.current = ''; setMicWarningState('') }, [])

  useEffect(() => () => teardown(), [teardown])

  const live = ['connecting', 'listening', 'thinking', 'speaking', 'reconnecting'].includes(status)
  return {
    status, live, captions, tools, confirm, usage, elapsed, maxSeconds, muted, error, warning, micWarning, micInfo, endedReason, info,
    levelsRef, start, stop, setMuted, switchMic, respond, sendText, reset,
  }
}
