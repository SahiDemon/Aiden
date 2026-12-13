import React, { useState, useEffect } from 'react'
import { Zap, RotateCcw, ArrowUpRight } from 'lucide-react'
import { toast } from 'react-hot-toast'
import api from '../../lib/api'
// The card is on screen before the Booster page ever loads, so it brings its own styles.
import './booster.css'

export default function BoosterCard({ connected, boosterUpdate, onOpenBooster }) {
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!connected) return
    api.getBoosterStatus().then(setStatus).catch(() => {})
  }, [connected])

  useEffect(() => {
    if (boosterUpdate) setStatus(prev => ({ ...(prev || {}), ...boosterUpdate }))
  }, [boosterUpdate])

  const active = Boolean(status?.active)
  const managed = status?.summary?.total_managed || 0
  const freedMb = status?.summary?.ram_freed_mb || 0
  const freedLabel = freedMb >= 1024 ? `${(freedMb / 1024).toFixed(1)} GB` : `${Math.round(freedMb)} MB`

  const toggle = async () => {
    setBusy(true)
    try {
      const res = active ? await api.triggerRestore() : await api.triggerBoost()
      if (res?.status) setStatus(res.status)
      if (res?.failed?.length) toast.error(res.message, { duration: 7000 })
      else toast.success(res?.message || (active ? 'Apps restored' : 'PC boosted'))
    } catch (error) {
      toast.error(error.message || 'Booster action failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="liquid-glass-card booster-mini-card">
      <div className="booster-mini-top">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Zap size={16} style={{ color: active ? 'var(--amber)' : 'var(--quiet)' }} />
          <strong style={{ fontSize: 13 }}>Game Booster</strong>
        </div>
        <span style={{ fontSize: 10, color: active ? 'var(--amber)' : 'var(--quiet)' }}>
          {active ? `${managed} managed · ${freedLabel}` : 'Idle'}
        </span>
      </div>
      <div className="booster-mini-actions">
        <button
          className="booster-secondary-btn"
          style={{ justifyContent: 'center' }}
          onClick={toggle}
          disabled={!connected || busy}
        >
          {active ? <RotateCcw size={13} /> : <Zap size={13} />}
          {busy ? 'Working…' : active ? 'Restore' : 'Boost PC'}
        </button>
        <button
          className="booster-secondary-btn"
          style={{ justifyContent: 'center' }}
          onClick={onOpenBooster}
        >
          Manage
          <ArrowUpRight size={13} />
        </button>
      </div>
    </div>
  )
}
