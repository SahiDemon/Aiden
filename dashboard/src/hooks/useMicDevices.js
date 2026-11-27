import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { chooseDevice, listInputs, loadSavedMic, measureLevel, openMicStream, saveMic } from './micDevices'

const hasMediaDevices = () => typeof navigator !== 'undefined' && !!navigator.mediaDevices

/**
 * Audio inputs for the Live page: list (refreshed on `devicechange`), the saved choice, and the
 * device Aiden will open. `choice.note` explains an automatic pick.
 */
export function useMicDevices() {
  const [listing, setListing] = useState({ hasLabels: false, devices: [] })
  const [saved, setSaved] = useState(loadSavedMic)
  const [asking, setAsking] = useState(false)
  const [permissionError, setPermissionError] = useState('')
  const mounted = useRef(true)

  const refresh = useCallback(async () => {
    if (!hasMediaDevices() || !navigator.mediaDevices.enumerateDevices) return
    try {
      const next = await listInputs()
      if (mounted.current) setListing(next)
    } catch { /* leave the previous list */ }
  }, [])

  useEffect(() => {
    mounted.current = true
    refresh()
    const media = hasMediaDevices() ? navigator.mediaDevices : null
    if (media && media.addEventListener) media.addEventListener('devicechange', refresh)
    return () => {
      mounted.current = false
      if (media && media.removeEventListener) media.removeEventListener('devicechange', refresh)
    }
  }, [refresh])

  const choice = useMemo(() => chooseDevice(listing.devices, saved, listing.hasLabels), [listing, saved])

  const select = useCallback(deviceId => {
    const device = listing.devices.find(d => d.deviceId === deviceId)
    const pref = deviceId ? { deviceId, label: device ? device.label : '' } : null
    saveMic(pref)
    setSaved(pref)
  }, [listing.devices])

  // Browsers hide device names until the mic was allowed once: ask briefly, release at once, re-list.
  const requestPermission = useCallback(async () => {
    if (!hasMediaDevices() || !navigator.mediaDevices.getUserMedia) return
    setAsking(true); setPermissionError('')
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      stream.getTracks().forEach(track => track.stop())
      await refresh()
    } catch (err) {
      if (mounted.current) setPermissionError(err?.name === 'NotAllowedError' ? 'Microphone permission was denied.' : "Couldn't open a microphone.")
    } finally {
      if (mounted.current) setAsking(false)
    }
  }, [refresh])

  return { devices: listing.devices, hasLabels: listing.hasLabels, choice, select, refresh, requestPermission, asking, permissionError }
}

/**
 * Local "Test mic" meter: opens the chosen input, reports a level for a bar, and nothing else.
 * Audio never leaves the page. Released on stop(), device change (it reopens the new one), and unmount.
 */
export function useMicMeter(deviceId, onOpened) {
  const [testing, setTesting] = useState(false)
  const [level, setLevel] = useState(0)
  const [error, setError] = useState('')
  const resource = useRef(null)
  const token = useRef(0)
  const wanted = useRef(false)
  const deviceRef = useRef(deviceId)
  const openedRef = useRef(onOpened)
  deviceRef.current = deviceId
  openedRef.current = onOpened

  const release = useCallback(() => {
    token.current += 1
    const res = resource.current
    resource.current = null
    if (!res) return
    clearInterval(res.timer)
    try { res.source.disconnect() } catch { /* already gone */ }
    res.stream.getTracks().forEach(track => track.stop())
    res.ctx.close().catch(() => {})
  }, [])

  const stop = useCallback(() => {
    wanted.current = false
    release()
    setTesting(false); setLevel(0)
  }, [release])

  const open = useCallback(async () => {
    release()
    const mine = token.current
    wanted.current = true
    setTesting(true); setError('')
    try {
      const stream = await openMicStream(deviceRef.current, { fallback: false })
      if (token.current !== mine) { stream.getTracks().forEach(track => track.stop()); return }
      const ctx = new (window.AudioContext || window.webkitAudioContext)()
      const source = ctx.createMediaStreamSource(stream)
      const analyser = ctx.createAnalyser(); analyser.fftSize = 512
      source.connect(analyser)
      const timer = setInterval(() => setLevel(prev => {
        const next = measureLevel(analyser)
        return next > prev ? next : prev + (next - prev) * 0.35
      }), 80)
      resource.current = { stream, ctx, source, timer }
      if (openedRef.current) openedRef.current()
    } catch (err) {
      if (token.current !== mine) return
      wanted.current = false
      setTesting(false)
      setError(err?.name === 'NotAllowedError' ? 'Microphone permission was denied.' : "Couldn't open that microphone.")
    }
  }, [release])

  // Changing the input while testing releases the old stream and opens the new one.
  useEffect(() => { if (wanted.current) open() }, [deviceId, open])
  useEffect(() => () => { wanted.current = false; release() }, [release])

  return { testing, level, error, start: open, stop }
}
