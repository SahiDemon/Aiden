import React, { useEffect, useRef, useState } from 'react'
import { ShieldAlert } from 'lucide-react'
import { toast } from 'react-hot-toast'
import api from '../lib/api'
import { getPasskey, passkeysSupported } from '../lib/passkey'
import './RemoteConfirm.css'

// Confirm stays inert briefly so a stray tap right as the card appears can never approve by accident.
export const ARM_DELAY_MS = 600

function Card({ item, onDone }) {
  const [armed, setArmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [left, setLeft] = useState(() => Math.max(0, item.expiresAt - Date.now()))
  const [status, setStatus] = useState(null)
  const answered = useRef(false)

  useEffect(() => { api.getPasskeyStatus().then(setStatus).catch(() => setStatus({})) }, [item.id])
  // On the PC itself a tap is enough; on a remote device with a passkey, approving means proving it is you.
  const needsPasskey = Boolean(item.requires_passkey && status && !status.local)

  const verify = async () => {
    if (answered.current || !armed) return
    answered.current = true
    setBusy(true)
    try {
      const { options } = await api.confirmationChallenge(item.id)
      const credential = await getPasskey(options)
      const result = await api.decideConfirmation(item.id, true, credential)
      if (result && result.success === false) toast.error(result.message || 'That did not work')
      else {
        const fresh = await api.getPasskeyStatus().catch(() => null)
        if (fresh?.grant_seconds_left > 0) toast.success(`Verified. No more prompts for about ${Math.ceil(fresh.grant_seconds_left / 60)} minutes.`)
      }
      onDone(item.id)
    } catch (error) {
      // Keep the card so you can try again; the request stays valid until it expires.
      toast.error(error.name === 'NotAllowedError' ? 'Verification was cancelled' : error.message || 'Verification failed')
      answered.current = false
      setBusy(false)
    }
  }

  const answer = async approved => {
    if (answered.current || (approved && !armed)) return
    answered.current = true
    setBusy(true)
    try {
      const result = await api.decideConfirmation(item.id, approved)
      if (approved && result && result.success === false) toast.error(result.message || 'That did not work')
    } catch (error) {
      toast.error(error.message || 'That request is no longer available')
    } finally {
      onDone(item.id)
    }
  }

  useEffect(() => {
    const arm = setTimeout(() => setArmed(true), ARM_DELAY_MS)
    const tick = setInterval(() => {
      const remaining = Math.max(0, item.expiresAt - Date.now())
      setLeft(remaining)
      if (remaining <= 0) { clearInterval(tick); onDone(item.id) }
    }, 500)
    return () => { clearTimeout(arm); clearInterval(tick) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item.id, item.expiresAt])

  const seconds = Math.ceil(left / 1000)
  const lines = item.summaries?.length ? item.summaries : [item.summary]
  return (
    <section className="remote-confirm" role="alertdialog" aria-labelledby={`rc-title-${item.id}`} aria-describedby={`rc-note-${item.id}`}>
      <p className="remote-confirm-eyebrow" id={`rc-title-${item.id}`}><ShieldAlert size={14} aria-hidden="true" /> Needs your OK</p>
      <ul className="remote-confirm-list">{lines.map(line => <li key={line}>Aiden wants to {line}</li>)}</ul>
      <p className="remote-confirm-note" id={`rc-note-${item.id}`}>Asked from a remote device. It cancels itself in {seconds}s.</p>
      <div className="remote-confirm-actions">
        <button type="button" className="remote-confirm-cancel" disabled={busy} onClick={() => answer(false)}>Cancel</button>
        {needsPasskey
          ? <button type="button" className="remote-confirm-ok" disabled={busy || !armed || !passkeysSupported()} onClick={verify}>Verify with fingerprint or face</button>
          : <button type="button" className="remote-confirm-ok" disabled={busy || !armed || !status} onClick={() => answer(true)}>Confirm</button>}
      </div>
    </section>
  )
}

/** Shows one waiting request at a time. Cancel is the default; Confirm arms after a short delay. */
export default function RemoteConfirm({ confirmations = [], onDone }) {
  const item = confirmations[0]
  if (!item) return null
  return (
    <div className="remote-confirm-layer" aria-live="assertive">
      <Card key={item.id} item={item} onDone={onDone} />
      {confirmations.length > 1 && <p className="remote-confirm-more">{confirmations.length - 1} more waiting</p>}
    </div>
  )
}
