import React, { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Keyboard, Mic, MicOff, Square, History, ArrowUp } from 'lucide-react'
import MagneticButton from './MagneticButton'
import MicSwitcher from './MicSwitcher'

function TextRow({ open, onSend }) {
  const [value, setValue] = useState('')
  const input = useRef(null)
  useEffect(() => { if (open && input.current) input.current.focus() }, [open])
  const submit = event => {
    event.preventDefault()
    if (!value.trim()) return
    onSend(value.trim()); setValue('')
  }
  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.form
          className="lv-typebar" onSubmit={submit}
          initial={{ opacity: 0, y: 10, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 6, scale: 0.98, transition: { duration: 0.12 } }}
          transition={{ type: 'spring', stiffness: 460, damping: 34 }}
        >
          <label className="lv-sr" htmlFor="lv-type">Type a message to Aiden</label>
          <input ref={input} id="lv-type" value={value} onChange={event => setValue(event.target.value)} placeholder="Type to Aiden…" autoComplete="off" enterKeyHint="send" />
          <button type="submit" className="lv-send" aria-label="Send message" disabled={!value.trim()}><ArrowUp size={18} /></button>
        </motion.form>
      )}
    </AnimatePresence>
  )
}

/** Bottom dock: type, mute, stop, history. Mute and Stop are the two big targets. */
export default function LiveControls({ muted, onMute, onStop, typing, onToggleTyping, onSend, historyOpen, onToggleHistory, canSend = true, micDevices, micCurrent, onSwitchMic }) {
  return (
    <div className="lv-controls">
      {canSend && <TextRow open={typing} onSend={onSend} />}
      <div className="lv-dock" role="toolbar" aria-label="Live controls">
        {canSend && (
          <button type="button" className={`lv-icon-btn ${typing ? 'is-on' : ''}`} aria-label="Type a message" aria-pressed={typing} onClick={onToggleTyping}><Keyboard size={20} /></button>
        )}
        <MagneticButton className={`lv-mute ${muted ? 'is-muted' : ''}`} aria-pressed={muted} aria-label={muted ? 'Unmute microphone' : 'Mute microphone'} onClick={() => onMute(!muted)} strength={0.22}>
          <span className="lv-mute-icon">{muted ? <MicOff size={24} /> : <Mic size={24} />}</span>
          <kbd className="lv-kbd" aria-hidden="true">Space</kbd>
        </MagneticButton>
        <MagneticButton className="lv-stop" aria-label="Stop Live session" onClick={onStop} strength={0.18}>
          <Square size={16} fill="currentColor" aria-hidden="true" /><span>Stop</span><kbd className="lv-kbd" aria-hidden="true">Esc</kbd>
        </MagneticButton>
        {onSwitchMic && micDevices && micDevices.length > 0 && (
          <MicSwitcher devices={micDevices} current={micCurrent} onSelect={onSwitchMic} label={micCurrent && micCurrent.label ? `Microphone: ${micCurrent.label}. Switch microphone` : 'Switch microphone'} direction="up" />
        )}
        <button type="button" className={`lv-icon-btn ${historyOpen ? 'is-on' : ''}`} aria-label="Show conversation history" aria-pressed={historyOpen} onClick={onToggleHistory}><History size={20} /></button>
      </div>
    </div>
  )
}
