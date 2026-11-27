import React, { useEffect, useRef } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { X } from 'lucide-react'

const PLACEHOLDER = {
  preparing: 'Getting the microphone ready…',
  connecting: 'Connecting to Aiden…',
  reconnecting: 'Connection dropped. Reconnecting…',
  listening: 'Go ahead. I’m listening.',
  thinking: 'One moment…',
  speaking: '',
}

/** Words mount once and fade in; React keeps earlier words in place as the text grows. */
function Words({ text }) {
  const parts = String(text || '').split(/(\s+)/)
  return parts.map((part, index) => (/^\s+$/.test(part) || !part ? part : <span key={index} className="lv-word">{part}</span>))
}

const AGE = [1, 0.5, 0.24]

export default function LiveCaptions({ captions = [], status = 'listening', muted = false }) {
  const recent = (captions || []).filter(c => c && c.text).slice(-3)
  const placeholder = muted && status === 'listening' ? 'You’re muted. Press Space to talk again.' : PLACEHOLDER[status]
  return (
    <div className="lv-captions" aria-label="Captions">
      <div className="lv-caption-stack">
        <AnimatePresence initial={false} mode="popLayout">
          {recent.length === 0 && placeholder ? (
            <motion.p key="placeholder" className="lv-caption-hint" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.25 }}>{placeholder}</motion.p>
          ) : recent.map((caption, index) => {
            const age = recent.length - 1 - index
            return (
              <motion.p
                key={caption.id}
                layout="position"
                className={`lv-caption is-${caption.role} ${caption.final ? 'is-final' : 'is-live'} ${caption.interrupted ? 'is-cut' : ''}`}
                initial={{ opacity: 0, y: 14 }}
                animate={{ opacity: AGE[age] ?? 0.2, y: 0 }}
                exit={{ opacity: 0, transition: { duration: 0.15 } }}
                transition={{ type: 'spring', stiffness: 300, damping: 34 }}
              >
                <span className="lv-who">{caption.role === 'user' ? 'You' : 'Aiden'}</span>
                <Words text={caption.text} />
                {caption.interrupted && <em className="lv-cutmark">cut off</em>}
              </motion.p>
            )
          })}
        </AnimatePresence>
      </div>
    </div>
  )
}

/** Full transcript, slides in from the side (bottom on phones). */
export function CaptionHistory({ open, captions = [], onClose }) {
  const endRef = useRef(null)
  const closeRef = useRef(null)
  useEffect(() => { if (open && endRef.current && endRef.current.scrollIntoView) endRef.current.scrollIntoView({ block: 'end' }) }, [open, captions])
  useEffect(() => { if (open && closeRef.current) closeRef.current.focus() }, [open])
  return (
    <AnimatePresence>
      {open && (
        <motion.aside
          className="lv-history" aria-label="Conversation so far"
          initial={{ x: '102%' }} animate={{ x: 0 }} exit={{ x: '102%' }}
          transition={{ type: 'spring', stiffness: 380, damping: 40 }}
        >
          <header><h2>This session</h2><button ref={closeRef} type="button" className="lv-icon-btn" aria-label="Close history" onClick={onClose}><X size={18} /></button></header>
          <div className="lv-history-list" role="log" aria-live="off">
            {captions.filter(c => c && c.text).length === 0 && <p className="lv-caption-hint">Nothing said yet.</p>}
            {captions.filter(c => c && c.text).map(caption => (
              <p key={caption.id} className={`lv-line is-${caption.role}`}><span className="lv-who">{caption.role === 'user' ? 'You' : 'Aiden'}</span>{caption.text}{caption.interrupted && <em className="lv-cutmark">cut off</em>}</p>
            ))}
            <div ref={endRef} />
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  )
}
