import React, { useEffect, useState } from 'react'
import api from '../../lib/api'
import ScheduledActionCard from './ScheduledActionCard'

// A scheduled action in the conversation. Live state comes from the server's timer
// events; a card restored from history asks the server once for the outcome.
export default function ChatTimerCard({ timerId, fallback, lookup, onCancel }) {
  const live = lookup?.[timerId]
  const [fetched, setFetched] = useState(null)

  useEffect(() => {
    if (live || !timerId || typeof api.getTimer !== 'function') return undefined
    let active = true
    api.getTimer(timerId)
      .then(result => { if (active && result?.timer) setFetched(result.timer) })
      .catch(() => {})
    return () => { active = false }
  }, [live, timerId])

  const timer = live || fetched || { id: timerId, ...(fallback || {}) }
  return <ScheduledActionCard timer={timer} onCancel={onCancel} />
}
