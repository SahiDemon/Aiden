import { useCallback, useEffect, useRef, useState } from 'react'
import api from '../lib/api'

const IDLE = { key: null, status: 'idle', error: '' }

/**
 * Plays a server-generated voice sample in the browser (never on the PC speakers).
 * One preview at a time: starting another one, or toggling the same one, stops the previous.
 * status: 'idle' | 'loading' | 'playing' | 'error'
 */
export default function useVoicePreview() {
  const [state, setState] = useState(IDLE)
  const stateRef = useRef(IDLE)
  const controllerRef = useRef(null)
  const audioRef = useRef(null)
  const urlRef = useRef(null)
  const seq = useRef(0)

  const commit = useCallback((next) => {
    stateRef.current = next
    setState(next)
  }, [])

  const teardown = useCallback(() => {
    seq.current += 1
    if (controllerRef.current) {
      controllerRef.current.abort()
      controllerRef.current = null
    }
    const audio = audioRef.current
    if (audio) {
      audio.onended = null
      audio.onerror = null
      try { audio.pause() } catch (error) { /* already stopped */ }
      audioRef.current = null
    }
    if (urlRef.current) {
      URL.revokeObjectURL(urlRef.current)
      urlRef.current = null
    }
  }, [])

  const stop = useCallback(() => {
    teardown()
    commit(IDLE)
  }, [teardown, commit])

  const start = useCallback(async (key, body) => {
    teardown()
    const id = seq.current
    const controller = new AbortController()
    controllerRef.current = controller
    commit({ key, status: 'loading', error: '' })
    try {
      const blob = await api.previewSpeech(body, { signal: controller.signal })
      if (id !== seq.current) return
      controllerRef.current = null
      const url = URL.createObjectURL(blob)
      urlRef.current = url
      const audio = new Audio(url)
      audioRef.current = audio
      audio.onended = () => {
        if (id !== seq.current) return
        teardown()
        commit(IDLE)
      }
      audio.onerror = () => {
        if (id !== seq.current) return
        teardown()
        commit({ key, status: 'error', error: 'This audio could not be played.' })
      }
      await audio.play()
      if (id !== seq.current) return
      commit({ key, status: 'playing', error: '' })
    } catch (error) {
      if (id !== seq.current || error?.name === 'AbortError') return
      teardown()
      commit({ key, status: 'error', error: error?.message || 'Preview failed' })
    }
  }, [teardown, commit])

  const toggle = useCallback((key, body) => {
    const current = stateRef.current
    if (current.key === key && (current.status === 'loading' || current.status === 'playing')) {
      stop()
      return
    }
    void start(key, body)
  }, [start, stop])

  useEffect(() => teardown, [teardown])

  return { ...state, toggle, stop }
}
