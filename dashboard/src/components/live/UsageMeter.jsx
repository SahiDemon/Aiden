import React from 'react'
import { AlertTriangle } from 'lucide-react'

export const formatClock = seconds => {
  const total = Math.max(0, Math.floor(Number(seconds) || 0))
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}
export const formatUsd = value => {
  const n = Number(value)
  if (!Number.isFinite(n)) return '$0.00'
  return `$${n.toFixed(n > 0 && n < 0.1 ? 3 : 2)}`
}

const RING = 2 * Math.PI * 9
const LABELS = { preparing: 'STARTING', connecting: 'CONNECTING', reconnecting: 'RECONNECTING' }

/** The "you are on air" capsule: state, mic, session clock with a progress ring, cost, and today's budget. */
export default function UsageMeter({ status = 'listening', muted = false, elapsed = 0, maxSeconds = 0, usage = null, warning = '', micWarning = '', micAction = null }) {
  const connecting = Boolean(LABELS[status])
  const progress = maxSeconds > 0 ? Math.min(1, elapsed / maxSeconds) : 0
  const limit = Number(usage?.day_limit_usd) || 0
  const spent = Number(usage?.day_spent_usd) || 0
  const budget = limit > 0 ? Math.min(1, spent / limit) : 0
  const nearEnd = maxSeconds > 0 && maxSeconds - elapsed < 60
  return (
    <div className="lv-meter">
      <div className={`lv-capsule ${connecting ? 'is-connecting' : ''}`} role="group" aria-label="Live session">
        <span className="lv-onair"><i aria-hidden="true" />{LABELS[status] || 'LIVE'}</span>
        {!connecting && <span className={`lv-mic ${muted ? 'is-off' : ''}`}>{muted ? 'mic off' : 'mic on'}</span>}
        {!connecting && <span className="lv-clock" role="timer" aria-label={`Session time ${formatClock(elapsed)}${maxSeconds ? ` of ${formatClock(maxSeconds)}` : ''}`}>
          {maxSeconds > 0 && (
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
              <circle cx="12" cy="12" r="9" className="lv-ring-track" />
              <circle cx="12" cy="12" r="9" className={`lv-ring-fill ${nearEnd ? 'is-near' : ''}`} strokeDasharray={RING} strokeDashoffset={RING * (1 - progress)} transform="rotate(-90 12 12)" />
            </svg>
          )}
          <b>{formatClock(elapsed)}</b>{maxSeconds > 0 && <small>/{formatClock(maxSeconds)}</small>}
        </span>}
        {!connecting && <span className="lv-cost" aria-label={`Cost so far ${formatUsd(usage?.cost_usd || 0)}`}>{formatUsd(usage?.cost_usd || 0)}</span>}
      </div>
      {limit > 0 && (
        <div className="lv-budget" role="img" aria-label={`Today ${formatUsd(spent)} of ${formatUsd(limit)}`} title={`Today ${formatUsd(spent)} of ${formatUsd(limit)}`}>
          <span className="lv-budget-track"><span className="lv-budget-fill" style={{ transform: `scaleX(${budget})` }} /></span>
          <small>{formatUsd(spent)} of {formatUsd(limit)} today</small>
        </div>
      )}
      {warning && <p className="lv-warning" role="status"><AlertTriangle size={14} aria-hidden="true" />{warning}</p>}
      <div className="lv-mic-alerts" aria-live="polite">
        {micWarning && (
          <div className="lv-warning lv-mic-warning">
            <AlertTriangle size={14} aria-hidden="true" /><span>{micWarning}</span>{micAction}
          </div>
        )}
      </div>
    </div>
  )
}
