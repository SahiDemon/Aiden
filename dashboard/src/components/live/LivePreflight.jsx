import React, { useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { ChevronDown, Headphones, Lock, Mic, RotateCw, ArrowUpRight, WifiOff, AlertTriangle, KeyRound, Radio } from 'lucide-react'
import LiveOrb from './LiveOrb'
import MagneticButton from './MagneticButton'
import { formatClock, formatUsd } from './UsageMeter'
import { endReasonText } from '../../hooks/useLiveSession'

const EASE = [0.23, 1, 0.32, 1]
const rise = i => ({ initial: { opacity: 0, y: 18, filter: 'blur(6px)' }, animate: { opacity: 1, y: 0, filter: 'blur(0px)' }, transition: { duration: 0.7, delay: 0.06 + i * 0.07, ease: EASE } })

/** Radio group with roving tabindex and arrow-key selection. */
function Radios({ label, value, onChange, className, children }) {
  const ref = useRef(null)
  const onKeyDown = event => {
    const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }
    if (!keys[event.key] || !ref.current) return
    const items = Array.from(ref.current.querySelectorAll('[role="radio"]'))
    const index = items.indexOf(document.activeElement)
    if (index < 0 || !items.length) return
    event.preventDefault()
    const next = items[(index + keys[event.key] + items.length) % items.length]
    next.focus(); next.click()
  }
  return <div ref={ref} role="radiogroup" aria-label={label} className={className} onKeyDown={onKeyDown} data-value={value}>{children}</div>
}

function useMicPermission() {
  const [state, setState] = useState('unknown')
  useEffect(() => {
    let status
    let cancelled = false
    try {
      if (navigator.permissions && navigator.permissions.query) {
        navigator.permissions.query({ name: 'microphone' }).then(result => {
          if (cancelled) return
          status = result
          setState(result.state)
          result.onchange = () => setState(result.state)
        }).catch(() => {})
      }
    } catch { /* Permission API unavailable. */ }
    return () => { cancelled = true; if (status) status.onchange = null }
  }, [])
  return state
}

export function blockerFor(svc, micOk) {
  if (svc.state === 'error') return { icon: WifiOff, title: 'Can’t reach Live', body: 'Aiden’s Live service didn’t answer. Check that Aiden is running on your PC.', retry: true }
  if (svc.state !== 'ready' || !svc.data) return null
  const data = svc.data
  if (!data.enabled) return { icon: Lock, title: 'Live is turned off', body: 'Set LIVE_ENABLED=true in Aiden’s .env and restart to use it.' }
  if (!data.configured) return { icon: KeyRound, title: 'A Gemini key is needed', body: 'Add a Gemini API key to Aiden’s .env, restart, then come back.' }
  if (!micOk) return { icon: Mic, title: 'Microphone unavailable here', body: 'Browsers only share the mic over HTTPS or on localhost. Open Aiden through your secure address.' }
  if (data.active) return { icon: Radio, title: 'Live is already running', body: 'Another tab or device has a session open. End it there first.' }
  return null
}

export default function LivePreflight({ svc, status, error, endedReason, usage, elapsed, micOk, model, voice, onModel, onVoice, onGo, onAgain, onRetry, levelsRef, mic: mics = null, meter = null }) {
  const data = svc.data || {}
  const mic = useMicPermission()
  const [open, setOpen] = useState(() => !(typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(max-width: 900px)').matches))
  const blocker = blockerFor(svc, micOk)
  const finished = status === 'ended' || status === 'error'
  const models = data.models && data.models.length ? data.models : (data.model ? [{ id: data.model, label: data.model }] : [])
  const voices = data.voices || []
  const modelLabel = (models.find(m => m.id === model) || {}).label || model || '—'
  const perMinute = data.pricing && Number(data.pricing.approx_usd_per_minute)
  const limit = data.budget ? Number(data.budget.day_limit_usd) : 0
  const spent = data.budget ? Number(data.budget.day_spent_usd) : 0
  const used = limit > 0 ? Math.min(1, spent / limit) : 0
  const loading = svc.state === 'loading'
  const canGo = !blocker && !loading
  const cost = usage && Number.isFinite(Number(usage.cost_usd)) ? usage.cost_usd : null

  return (
    <div className="lv-ready">
      <div className="lv-ready-orb">
        <LiveOrb status={finished ? status : 'idle'} levelsRef={levelsRef} />
      </div>

      <div className="lv-ready-copy">
        <motion.p className="lv-eyebrow" {...rise(0)}><i aria-hidden="true" />Aiden Live</motion.p>
        <motion.h1 {...rise(1)}>Talk to Aiden, <span>out loud.</span></motion.h1>
        <motion.p className="lv-lede" {...rise(2)}>A live voice line. Interrupt whenever you like. It can search the web and run things on your PC while you talk.</motion.p>

        {status === 'ended' && (
          <motion.div className="lv-notice is-ended" role="status" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4, ease: EASE }}>
            <strong>Session ended</strong>
            <span>{endReasonText(endedReason)}{elapsed > 0 ? ` ${formatClock(elapsed)} on air` : ''}{cost !== null ? `, ${formatUsd(cost)} used.` : '.'}</span>
          </motion.div>
        )}
        {status === 'error' && (
          <motion.div className="lv-notice is-error" role="alert" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4, ease: EASE }}>
            <AlertTriangle size={16} aria-hidden="true" /><span>{error || 'Live hit a problem.'}</span>
          </motion.div>
        )}
        {blocker && (
          <motion.div className="lv-blocker" role="status" {...rise(3)}>
            <blocker.icon size={20} aria-hidden="true" />
            <div><strong>{blocker.title}</strong><p>{blocker.body}</p></div>
            {blocker.retry && <button type="button" className="lv-btn-ghost" onClick={onRetry}><RotateCw size={14} aria-hidden="true" />Retry</button>}
          </motion.div>
        )}

        <motion.div className="lv-cta-row" {...rise(3)}>
          <MagneticButton
            className={`lv-go ${canGo ? '' : 'is-off'}`}
            disabled={!canGo}
            aria-busy={loading || undefined}
            onClick={finished ? onAgain : onGo}
            strength={0.22}
          >
            <span className="lv-go-label">{loading ? 'Checking…' : finished ? 'Start again' : 'Go live'}</span>
            <span className="lv-go-icon" aria-hidden="true">{finished ? <RotateCw size={20} /> : <ArrowUpRight size={22} />}</span>
          </MagneticButton>
          <p className="lv-fine">The mic opens only while you’re live.</p>
        </motion.div>
        <p className="lv-mic-note" role="status" aria-live="polite">{mics && mics.choice.note ? mics.choice.note : ''}</p>

        <motion.section className="lv-setup" aria-label="Session setup" {...rise(4)}>
          <button type="button" className="lv-setup-toggle" aria-expanded={open} aria-controls="lv-setup-body" onClick={() => setOpen(v => !v)}>
            <span>Session setup</span>
            <small>{loading ? 'Loading…' : `${modelLabel} · ${voice || 'default voice'}`}</small>
            <ChevronDown size={16} aria-hidden="true" />
          </button>
          <div id="lv-setup-body" className={`lv-setup-body ${open ? 'is-open' : ''}`}>
            <div className="lv-setup-inner">
              {loading ? (
                <div className="lv-skeleton" aria-hidden="true"><i /><i /><i /></div>
              ) : (
                <>
                  {mics && (
                    <div className="lv-field lv-mic-field">
                      <label className="lv-label" htmlFor="lv-mic-select">Microphone</label>
                      <div className="lv-mic-row">
                        <select id="lv-mic-select" className="lv-select" value={mics.choice.deviceId} onChange={event => mics.select(event.target.value)}>
                          {!mics.devices.some(d => d.deviceId === mics.choice.deviceId) && <option value={mics.choice.deviceId}>{mics.choice.label}</option>}
                          {mics.devices.map(d => <option key={d.deviceId || 'default'} value={d.deviceId}>{d.label}{d.virtual ? ' (virtual)' : ''}</option>)}
                        </select>
                        {meter && (
                          <button type="button" className="lv-btn-ghost lv-mic-test" aria-pressed={meter.testing} onClick={meter.testing ? meter.stop : meter.start}>
                            {meter.testing ? 'Stop test' : 'Test mic'}
                          </button>
                        )}
                      </div>
                      {!mics.hasLabels && (
                        <button type="button" className="lv-mic-allow" disabled={mics.asking} onClick={mics.requestPermission}>Allow microphone to see devices</button>
                      )}
                      {meter && meter.testing && (
                        <div className="lv-mic-meter">
                          <div className="lv-mic-bar" role="meter" aria-label="Microphone level" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(meter.level * 100)}>
                            <span style={{ transform: `scaleX(${Math.min(1, meter.level)})` }} />
                          </div>
                          <small>Say something — the bar should move.</small>
                        </div>
                      )}
                      <p className="lv-mic-problem" role="status" aria-live="polite">{(meter && meter.error) || mics.permissionError || ''}</p>
                    </div>
                  )}
                  {models.length > 0 && (
                    <div className="lv-field">
                      <p className="lv-label" id="lv-model-label">Model</p>
                      <Radios label="Model" value={model} className="lv-segment">
                        {models.map(m => (
                          <button key={m.id} type="button" role="radio" aria-checked={model === m.id} tabIndex={model === m.id ? 0 : -1} className={model === m.id ? 'is-selected' : ''} onClick={() => onModel(m.id)}>
                            {model === m.id && <motion.span layoutId="lv-model-pill" className="lv-pill-bg" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
                            <span className="lv-seg-label">{m.label || m.id}</span>
                          </button>
                        ))}
                      </Radios>
                    </div>
                  )}
                  {voices.length > 0 && (
                    <div className="lv-field">
                      <p className="lv-label">Voice</p>
                      <Radios label="Voice" value={voice} className="lv-voices">
                        {voices.map(v => (
                          <button key={v.name} type="button" role="radio" aria-checked={voice === v.name} tabIndex={voice === v.name ? 0 : -1} className={voice === v.name ? 'is-selected' : ''} onClick={() => onVoice(v.name)}>
                            {voice === v.name && <motion.span layoutId="lv-voice-pill" className="lv-pill-bg" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
                            <b>{v.name}</b>{v.note && <small>{v.note}</small>}
                          </button>
                        ))}
                      </Radios>
                    </div>
                  )}
                  <ul className="lv-checks">
                    <li className={mic === 'denied' || !micOk ? 'is-warn' : mic === 'granted' ? 'is-ok' : ''}>
                      <Mic size={16} aria-hidden="true" />
                      <span>{!micOk ? 'Microphone isn’t available in this browser context.' : mic === 'granted' ? 'Microphone is allowed.' : mic === 'denied' ? 'Microphone is blocked. Allow it in your browser’s site settings.' : 'Your browser will ask for the microphone when you go live.'}</span>
                    </li>
                    <li><Headphones size={16} aria-hidden="true" /><span>Headphones work best. Aiden can then hear you interrupt without hearing itself.</span></li>
                  </ul>
                  <div className="lv-cost-note">
                    <p>{perMinute > 0 ? <>About <b>{formatUsd(perMinute)}</b> a minute while live. Nothing when stopped.</> : 'You only pay while a session is running.'}</p>
                    {limit > 0 && (
                      <div className="lv-budget is-wide" role="img" aria-label={`Today ${formatUsd(spent)} of ${formatUsd(limit)}`}>
                        <span className="lv-budget-track"><span className="lv-budget-fill" style={{ transform: `scaleX(${used})` }} /></span>
                        <small>{formatUsd(spent)} of {formatUsd(limit)} today</small>
                      </div>
                    )}
                    {data.limits && <p className="lv-limits">Ends after {data.limits.max_session_minutes} min, or {data.limits.idle_timeout_seconds}s of silence.</p>}
                  </div>
                </>
              )}
            </div>
          </div>
        </motion.section>
      </div>
    </div>
  )
}
