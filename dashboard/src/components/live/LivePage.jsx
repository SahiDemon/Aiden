import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { MotionConfig, motion } from 'framer-motion'
import useLiveSession, { micSupported } from '../../hooks/useLiveSession'
import { useMicDevices, useMicMeter } from '../../hooks/useMicDevices'
import api from '../../lib/api'
import LiveOrb from './LiveOrb'
import LiveCaptions, { CaptionHistory } from './LiveCaptions'
import ToolActivity from './ToolActivity'
import ConfirmSheet from './ConfirmSheet'
import UsageMeter from './UsageMeter'
import LiveControls from './LiveControls'
import LivePreflight from './LivePreflight'
import MicSwitcher from './MicSwitcher'
import './live.css'

const ON_AIR = ['preparing', 'connecting', 'listening', 'thinking', 'speaking', 'reconnecting']
const STATE_TEXT = {
  preparing: 'Getting ready', connecting: 'Connecting', reconnecting: 'Reconnecting',
  listening: 'Listening', thinking: 'Thinking', speaking: 'Speaking',
}
const EASE = [0.23, 1, 0.32, 1]
const isInteractive = el => !!el && (['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'A'].includes(el.tagName) || el.isContentEditable)

export default function LivePage({ onLiveChange }) {
  const session = useLiveSession()
  const { status, captions, tools, confirm, usage, elapsed, maxSeconds, muted, error, warning, micWarning, micInfo, endedReason, levelsRef, start, stop, setMuted, switchMic, respond, sendText, reset } = session
  const [svc, setSvc] = useState({ state: 'loading', data: null })
  const [model, setModel] = useState('')
  const [voice, setVoice] = useState('')
  const [typing, setTyping] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const micOk = micSupported()
  const onAir = ON_AIR.includes(status)
  const mic = useMicDevices()
  const { refresh: refreshMics, select: selectMic } = mic
  const meter = useMicMeter(mic.choice.deviceId, refreshMics)
  const stopMeter = meter.stop

  const load = useCallback(() => {
    let cancelled = false
    setSvc(prev => ({ state: prev.data ? 'ready' : 'loading', data: prev.data }))
    Promise.resolve()
      .then(() => api.getLiveStatus())
      .then(data => {
        if (cancelled) return
        setSvc({ state: 'ready', data: data || {} })
        setModel(prev => prev || (data && data.model) || '')
        setVoice(prev => prev || (data && data.voice) || '')
      })
      .catch(() => { if (!cancelled) setSvc(prev => ({ state: 'error', data: prev.data })) })
    return () => { cancelled = true }
  }, [])
  useEffect(() => load(), [load])
  useEffect(() => { if (status === 'ended') return load(); return undefined }, [status, load])
  useEffect(() => { if (onLiveChange) onLiveChange(onAir) }, [onAir, onLiveChange])
  // Once a session has opened the mic, the browser reveals device names: re-list them. Never keep the test stream while live.
  useEffect(() => { if (onAir) { stopMeter(); refreshMics() } }, [onAir, stopMeter, refreshMics])
  useEffect(() => () => { if (onLiveChange) onLiveChange(false) }, [onLiveChange])
  useEffect(() => { if (!onAir) { setTyping(false); setHistoryOpen(false) } }, [onAir])

  // Space toggles the mic, Esc closes history or ends the session. The confirm sheet owns Esc while it is open.
  useEffect(() => {
    if (!onAir) return undefined
    const onKey = event => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (event.key === 'Escape') {
        if (confirm) return
        if (historyOpen) { setHistoryOpen(false); return }
        if (typing && isInteractive(event.target)) { setTyping(false); return }
        stop()
        return
      }
      if ((event.key === ' ' || event.code === 'Space') && !confirm && !isInteractive(event.target)) {
        event.preventDefault()
        setMuted(!muted)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onAir, confirm, historyOpen, typing, muted, stop, setMuted])

  const go = () => { stopMeter(); start({ model, voice, deviceId: mic.choice.deviceId }) }
  const again = () => { stopMeter(); reset(); start({ model, voice, deviceId: mic.choice.deviceId }) }
  const switchLive = async deviceId => {
    const ok = await switchMic(deviceId)
    if (ok) selectMic(deviceId)
    return ok
  }
  const pulseKey = useMemo(() => { const cut = (captions || []).filter(c => c && c.interrupted); return cut.length ? cut[cut.length - 1].id : 0 }, [captions])
  const label = muted && status === 'listening' ? 'Muted' : STATE_TEXT[status] || ''

  return (
    <MotionConfig reducedMotion="user">
      <section className="lv-stage" data-status={status} aria-label="Aiden Live">
        <div className="lv-ambient" aria-hidden="true" />
        <>
          {onAir ? (
            <motion.div key="live" className="lv-live" initial={{ opacity: 0, scale: 1.03 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.5, ease: EASE }}>
              <header className="lv-top">
                <UsageMeter status={status} muted={muted} elapsed={elapsed} maxSeconds={maxSeconds} usage={usage} warning={warning} micWarning={micWarning}
                  micAction={micWarning ? <MicSwitcher devices={mic.devices} current={micInfo} onSelect={switchLive} label="Switch microphone" direction="down" excludeCurrent showName /> : null} />
                <ToolActivity tools={tools} />
              </header>
              <div className="lv-center" role="img" aria-label={`Aiden is ${label.toLowerCase() || 'live'}`}>
                <LiveOrb status={status} muted={muted} levelsRef={levelsRef} pulseKey={pulseKey} />
                <p className="lv-state" key={label}>{label}</p>
              </div>
              <LiveCaptions captions={captions} status={status} muted={muted} />
              <LiveControls
                muted={muted} onMute={setMuted} onStop={stop}
                typing={typing} onToggleTyping={() => setTyping(v => !v)} onSend={sendText}
                historyOpen={historyOpen} onToggleHistory={() => setHistoryOpen(v => !v)}
                canSend={status !== 'preparing' && status !== 'connecting'}
                micDevices={mic.devices} micCurrent={micInfo} onSwitchMic={switchLive}
              />
            </motion.div>
          ) : (
            <motion.div key="ready" className="lv-ready-wrap" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.4, ease: EASE }}>
              <LivePreflight
                svc={svc} status={status} error={error} endedReason={endedReason} usage={usage} elapsed={elapsed}
                micOk={micOk} model={model} voice={voice} onModel={setModel} onVoice={setVoice}
                onGo={go} onAgain={again} onRetry={load} levelsRef={levelsRef} mic={mic} meter={meter}
              />
            </motion.div>
          )}
        </>
        <CaptionHistory open={historyOpen && onAir} captions={captions} onClose={() => setHistoryOpen(false)} />
        <ConfirmSheet confirm={confirm} onRespond={respond} />
        <p className="lv-sr" role="status" aria-live="polite">{onAir ? (label ? `Live: ${label}` : 'Live') : ''}</p>
      </section>
    </MotionConfig>
  )
}
