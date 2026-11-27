import React, { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ShieldAlert } from 'lucide-react'

const RADIUS = 26
const CIRC = 2 * Math.PI * RADIUS
// Confirm stays inert briefly so a stray Space/Enter (e.g. the mute shortcut) can never approve by accident.
export const ARM_DELAY_MS = 600

function Sheet({ confirm, onRespond }) {
  const confirmRef = useRef(null)
  const cancelRef = useRef(null)
  const answered = useRef(false)
  const armedRef = useRef(false)
  const ttlMs = Math.max(1000, (confirm.ttl || 30) * 1000)
  const [armed, setArmed] = useState(false)
  const [left, setLeft] = useState(() => Math.max(0, (confirm.expiresAt || Date.now() + ttlMs) - Date.now()))

  const answer = approved => {
    if (answered.current) return
    if (approved && !armedRef.current) return
    answered.current = true
    onRespond(confirm.id, approved)
  }

  useEffect(() => {
    const previous = document.activeElement
    if (cancelRef.current) cancelRef.current.focus() // the safe choice holds focus
    const arm = setTimeout(() => { armedRef.current = true; setArmed(true) }, ARM_DELAY_MS)
    return () => { clearTimeout(arm); if (previous && previous.focus) previous.focus() }
  }, [])

  useEffect(() => {
    const tick = () => {
      const remaining = Math.max(0, (confirm.expiresAt || 0) - Date.now())
      setLeft(remaining)
      if (remaining <= 0) answer(false)
    }
    const timer = setInterval(tick, 200)
    return () => clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirm.id, confirm.expiresAt])

  useEffect(() => {
    const onKey = event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); answer(false); return }
      if (event.key === ' ' || event.code === 'Space') { event.stopPropagation(); return } // never let Space reach the mute shortcut
      if (event.key === 'Tab') {
        const order = [cancelRef.current, confirmRef.current].filter(Boolean)
        if (!order.length) return
        const index = order.indexOf(document.activeElement)
        event.preventDefault()
        const next = event.shiftKey ? (index <= 0 ? order.length - 1 : index - 1) : (index + 1) % order.length
        order[next].focus()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirm.id])

  const seconds = Math.ceil(left / 1000)
  const progress = Math.max(0, Math.min(1, left / ttlMs))
  return (
    <>
      <motion.div className="lv-scrim" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.2 }} onClick={() => answer(false)} />
      <motion.div
        className="lv-sheet"
        role="alertdialog" aria-modal="true" aria-labelledby="lv-confirm-title" aria-describedby="lv-confirm-note"
        initial={{ y: '104%' }} animate={{ y: 0 }} exit={{ y: '104%' }}
        transition={{ type: 'spring', stiffness: 380, damping: 40, mass: 0.9 }}
      >
        <div className="lv-sheet-grip" aria-hidden="true" />
        <div className="lv-sheet-row">
          <div className="lv-countdown" aria-hidden="true">
            <svg viewBox="0 0 60 60" width="60" height="60">
              <circle cx="30" cy="30" r={RADIUS} className="lv-cd-track" />
              <circle cx="30" cy="30" r={RADIUS} className="lv-cd-fill" strokeDasharray={CIRC} strokeDashoffset={CIRC * (1 - progress)} transform="rotate(-90 30 30)" />
            </svg>
            <b>{seconds}</b>
          </div>
          <div className="lv-sheet-copy">
            <p className="lv-eyebrow"><ShieldAlert size={13} aria-hidden="true" /> Needs your OK</p>
            <h2 id="lv-confirm-title" className="lv-confirm-summary" tabIndex={-1}>{confirm.summary || 'Aiden wants to make a change on your PC.'}</h2>
            <p id="lv-confirm-note">{confirm.screenOnly ? 'Only the Confirm button works for this one. ' : 'You can also just say yes or no. '}It cancels itself in {seconds}s.</p>
          </div>
        </div>
        <div className="lv-sheet-actions">
          <button ref={cancelRef} type="button" className="lv-btn-ghost" onClick={() => answer(false)}>Cancel <kbd>Esc</kbd></button>
          <button ref={confirmRef} type="button" className="lv-btn-solid" disabled={!armed} aria-disabled={!armed} onClick={() => answer(true)}>Confirm</button>
        </div>
        <p className="lv-sr" role="status" aria-live="assertive">{`Confirmation needed: ${confirm.summary || 'a change on your PC'}. Choose Confirm or Cancel; Escape cancels.`}</p>
      </motion.div>
    </>
  )
}

/** Bottom sheet for dangerous actions. Focus starts on Cancel, Confirm arms after a short delay, Esc cancels, it times out with the server. */
export default function ConfirmSheet({ confirm, onRespond }) {
  return <AnimatePresence>{confirm && <Sheet key={confirm.id} confirm={confirm} onRespond={onRespond} />}</AnimatePresence>
}
