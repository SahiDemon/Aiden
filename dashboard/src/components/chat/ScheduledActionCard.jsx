import React, { useEffect, useState } from 'react'
import { AlarmClock, Check, Loader2, X } from 'lucide-react'
import { STATUS_TEXT, formatCountdown, formatDue, secondsLeft, statusOf, stepsOf } from '../../lib/schedule'
import './ScheduledActionCard.css'

// Re-render once a second while something is counting down.
export function useNow(active) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return undefined
    setNow(Date.now())
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [active])
  return now
}

const StepMark = ({ state, index }) => {
  if (state === 'done') return <Check size={12} strokeWidth={3} aria-hidden="true" />
  if (state === 'failed') return <X size={12} strokeWidth={3} aria-hidden="true" />
  if (state === 'running') return <Loader2 size={12} className="schedule-spin" aria-hidden="true" />
  return <span aria-hidden="true">{index + 1}</span>
}

function stepStates(steps, status) {
  // Per-step results arrive while it runs; fill in what the overall status implies.
  let runningGiven = false
  return steps.map(step => {
    if (step.state === 'done' || step.state === 'failed') return step.state
    if (status === 'running' && !runningGiven) { runningGiven = true; return 'running' }
    if (status === 'done') return 'done'
    return status === 'cancelled' || status === 'missed' || status === 'failed' ? 'skipped' : 'pending'
  })
}

const DUE_WORD = { done: 'Ran', failed: 'Ran', running: 'Started', cancelled: 'Was due', missed: 'Was due' }
const STEP_STATE_TEXT ={ done: 'done', failed: 'failed', running: 'running now', skipped: 'did not run', pending: 'waiting' }

export default function ScheduledActionCard({ timer, onCancel, variant = 'chat' }) {
  const status = statusOf(timer)
  const waiting = status === 'waiting'
  const now = useNow(waiting)
  const [cancelling, setCancelling] = useState(false)
  if (!timer) return null

  const steps = stepsOf(timer)
  const states = stepStates(steps, status)
  const left = secondsLeft(timer, now)
  const total = Math.max(1, Number(timer.duration_seconds) || left || 1)
  const progress = waiting ? Math.min(100, Math.max(0, 100 - (left / total) * 100)) : status === 'unknown' ? 0 : 100
  const due = formatDue(timer)
  const failedDetail = status === 'failed' || status === 'missed'
    ? (steps.some(step => step.detail) ? '' : timer.error_message)
    : ''

  const cancel = async () => {
    if (!onCancel || cancelling) return
    setCancelling(true)
    try { await onCancel(timer.id) } finally { setCancelling(false) }
  }

  return (
    <article className={`schedule-card schedule-${variant} is-${status}`} aria-label={`Scheduled action, ${STATUS_TEXT[status].toLowerCase()}`}>
      <header className="schedule-head">
        <span className="schedule-glyph"><AlarmClock size={16} aria-hidden="true" /></span>
        <div className="schedule-heading">
          <p className="schedule-kicker">{steps.length > 1 ? `Scheduled · ${steps.length} steps` : 'Scheduled'}</p>
          {due && <p className="schedule-due">{DUE_WORD[status] || 'At'} {due}</p>}
        </div>
        <span className={`schedule-status status-${status}`} role="status">
          <i aria-hidden="true" />{STATUS_TEXT[status]}
        </span>
      </header>

      {waiting && (
        <div className="schedule-clock">
          <time className="schedule-countdown" aria-label={`${left} seconds left`}>{formatCountdown(left)}</time>
          <span>left</span>
        </div>
      )}
      <div className="schedule-progress" aria-hidden="true"><i style={{ width: `${progress}%` }} /></div>

      <ol className="schedule-steps">
        {steps.map((step, index) => (
          <li key={`${index}-${step.label}`} className={`step-${states[index]}`}>
            <span className="step-mark"><StepMark state={states[index]} index={index} /></span>
            <span className="step-text">
              <span className="step-label">{step.label}</span>
              {step.detail && states[index] === 'failed' && <small className="step-detail">{step.detail}</small>}
            </span>
            <span className="sr-only">, {STEP_STATE_TEXT[states[index]]}</span>
          </li>
        ))}
      </ol>

      {failedDetail && <p className="schedule-error">{failedDetail}</p>}
      {waiting && onCancel && (
        <footer className="schedule-foot">
          <button type="button" className="schedule-cancel" onClick={cancel} disabled={cancelling}>
            {cancelling ? 'Cancelling…' : 'Cancel'}
          </button>
        </footer>
      )}
    </article>
  )
}
