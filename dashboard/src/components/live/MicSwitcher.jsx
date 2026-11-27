import React, { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Mic } from 'lucide-react'

const sameDevice = (device, current) => !!current && (current.deviceId === device.deviceId || (!current.deviceId && device.isDefault))

/** Real inputs first, virtual ones last. */
export const rankDevices = devices => [...(devices || [])].sort((a, b) => Number(a.virtual) - Number(b.virtual))

/**
 * Small menu button that lists audio inputs and calls onSelect(deviceId). Keyboard: Enter/Space/ArrowDown opens,
 * arrows move, Escape closes (and keeps the Live session running), Tab simply leaves.
 */
export default function MicSwitcher({ devices, current, onSelect, label = 'Microphone', className = '', direction = 'up', excludeCurrent = false, showName = false }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const root = useRef(null)
  const button = useRef(null)
  const list = rankDevices(devices).filter(d => !(excludeCurrent && sameDevice(d, current)))

  useEffect(() => {
    if (!open) return undefined
    const away = event => { if (root.current && !root.current.contains(event.target)) setOpen(false) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [open])

  const items = () => (root.current ? Array.from(root.current.querySelectorAll('[role^="menuitem"]')) : [])
  const focusItem = index => { const all = items(); if (all.length) all[(index + all.length) % all.length].focus() }

  const toggle = () => {
    setOpen(prev => !prev)
  }
  useEffect(() => {
    if (!open) return
    const all = items()
    const checked = all.findIndex(el => el.getAttribute('aria-checked') === 'true')
    if (all.length) all[Math.max(0, checked)].focus()
  }, [open])

  const onKeyDown = event => {
    if (event.key === 'Escape' && open) {
      event.preventDefault(); event.stopPropagation()
      setOpen(false); if (button.current) button.current.focus()
      return
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key]
    if (!step) return
    event.preventDefault()
    if (!open) { setOpen(true); return }
    const all = items()
    focusItem(all.indexOf(document.activeElement) + step)
  }
  const onBlur = event => { if (open && root.current && !root.current.contains(event.relatedTarget)) setOpen(false) }

  const pick = async device => {
    setOpen(false); if (button.current) button.current.focus()
    if (sameDevice(device, current)) return
    setBusy(true)
    try { await onSelect(device.deviceId) } finally { setBusy(false) }
  }

  if (!devices || devices.length === 0) return null
  return (
    <div ref={root} className={`lv-micsw is-${direction} ${className}`} onKeyDown={onKeyDown} onBlur={onBlur}>
      <button ref={button} type="button" className="lv-micsw-btn" aria-haspopup="menu" aria-expanded={open} aria-label={showName ? undefined : label} aria-busy={busy || undefined} disabled={busy} onClick={toggle}>
        <Mic size={showName ? 14 : 20} aria-hidden="true" />
        {showName ? <span>{label}</span> : null}
        <ChevronDown size={14} aria-hidden="true" />
      </button>
      {open && (
        <ul className="lv-micsw-menu" role="menu" aria-label="Microphones">
          {list.map(device => {
            const here = sameDevice(device, current)
            return (
              <li key={device.deviceId || 'default'} role="none">
                <button type="button" role="menuitemradio" aria-checked={here} tabIndex={-1} className={here ? 'is-current' : ''} onClick={() => pick(device)}>
                  <span className="lv-micsw-name">{device.label}</span>
                  {device.virtual && <small>virtual</small>}
                  {here && <Check size={14} aria-hidden="true" />}
                </button>
              </li>
            )
          })}
          {list.length === 0 && <li className="lv-micsw-empty" role="none">No other microphones found.</li>}
        </ul>
      )}
    </div>
  )
}
