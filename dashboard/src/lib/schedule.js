// Shared helpers for scheduled actions (chat card and the scheduled-actions dock).

const POWER_LABELS = {
  shutdown: 'Shut down the PC', restart: 'Restart the PC', sleep: 'Put the PC to sleep',
  hibernate: 'Hibernate the PC', lock: 'Lock the PC',
}

const titleCase = value => String(value || '')
  .replace(/[_.-]+/g, ' ')
  .trim()
  .replace(/^\w/, letter => letter.toUpperCase())

// Readable words for a step when the server did not send a label (older timers).
export function labelForCommand(command) {
  if (!command || typeof command !== 'object') return 'Scheduled action'
  const params = command.params || {}
  const action = String(params.action || '').toLowerCase()
  switch (command.type) {
    case 'system_command': return POWER_LABELS[action] || titleCase(action) || 'System action'
    case 'fan_control': {
      const target = params.target || params.operation || params.action
      return ['on', 'off'].includes(String(target)) ? `Turn the fan ${target}` : 'Control the fan'
    }
    case 'media_control': return `${titleCase(action) || 'Control'} ${titleCase(params.target) || 'media'}`
    case 'launch_app': return `Open ${params.name || 'an app'}`
    case 'kill_process': return `Close ${String(params.name || 'an app').replace(/\.exe$/i, '')}`
    default: return titleCase(command.type) || 'Scheduled action'
  }
}

export function stepsOf(timer) {
  if (!timer) return []
  if (Array.isArray(timer.steps) && timer.steps.length) {
    return timer.steps.map(step => (typeof step === 'string' ? { label: step } : step))
  }
  const data = timer.command_data
  if (data?.type === 'sequence') return (data.params?.commands || []).map(c => ({ label: labelForCommand(c), type: c.type, action: c.params?.action }))
  if (data?.type) return [{ label: labelForCommand(data), type: data.type, action: data.params?.action }]
  if (timer.action) return [{ label: POWER_LABELS[timer.action] || titleCase(timer.action), type: 'system_command', action: timer.action }]
  return []
}

// The server stores UTC; older payloads omit the zone.
export function dueAt(timer) {
  const raw = timer?.scheduled_time
  if (!raw) return null
  const text = /[zZ]|[+-]\d\d:?\d\d$/.test(raw) ? raw : `${raw}Z`
  const time = Date.parse(text)
  return Number.isNaN(time) ? null : time
}

export function secondsLeft(timer, now = Date.now()) {
  const due = dueAt(timer)
  if (due == null) return Math.max(0, Number(timer?.remaining_seconds) || 0)
  return Math.max(0, Math.round((due - now) / 1000))
}

export function formatCountdown(seconds) {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
    : `${minutes}:${String(secs).padStart(2, '0')}`
}

export function formatDue(timer) {
  const due = dueAt(timer)
  if (due == null) return ''
  const date = new Date(due)
  const sameDay = date.toDateString() === new Date().toDateString()
  const time = date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  return sameDay ? time : `${date.toLocaleDateString([], { weekday: 'short' })} ${time}`
}

// waiting | running | done | failed | cancelled | missed
export function statusOf(timer) {
  const status = String(timer?.status || (timer?.scheduled_time ? 'active' : 'unknown')).toLowerCase()
  if (status === 'active') return 'waiting'
  if (status === 'completed') return 'done'
  if (status === 'failed' && /expired during downtime/i.test(timer?.error_message || '')) return 'missed'
  return ['running', 'failed', 'cancelled'].includes(status) ? status : 'unknown'
}

export const STATUS_TEXT = {
  waiting: 'Waiting', running: 'Running', done: 'Done', failed: 'Failed', cancelled: 'Cancelled', missed: 'Missed',
  unknown: 'Scheduled',
}
