import React, { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  AlarmClock, AppWindow, BatteryCharging, Clock, Fan, Monitor, Mic, Music, Power, RotateCw, Search,
  Settings2, Sparkles, Square, Terminal, Timer,
} from 'lucide-react'

const ICONS = {
  launch_app: AppWindow, kill_process: Square, system_command: Power, system_control: Settings2, media_control: Music,
  fan_control: Fan, scheduled_command: AlarmClock, cancel_timer: Timer, wake_word_control: Mic, ups_control: BatteryCharging,
  shell_command: Terminal, self_termination: RotateCw, restart_application: RotateCw, get_pc_context: Monitor,
  get_active_timers: Timer, get_current_time: Clock,
}
export const toolIcon = name => ICONS[name] || (/search/i.test(name || '') ? Search : Sparkles)

const TERMINAL = ['done', 'failed', 'cancelled']
const SPRING = { type: 'spring', stiffness: 460, damping: 34, mass: 0.8 }

/** Spinner that resolves into a drawn check or cross. */
export function StatusGlyph({ status }) {
  if (status === 'running' || status === 'needs_confirmation') {
    return <svg className={`lv-glyph ${status === 'running' ? 'is-spin' : 'is-wait'}`} viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" className="lv-glyph-track" /><circle cx="10" cy="10" r="7.5" className="lv-glyph-arc" pathLength="100" strokeDasharray="28 72" /></svg>
  }
  const ok = status === 'done'
  return (
    <svg className={`lv-glyph ${ok ? 'is-ok' : 'is-bad'}`} viewBox="0 0 20 20" aria-hidden="true">
      <motion.circle cx="10" cy="10" r="8" className="lv-glyph-disc" initial={{ scale: 0.6, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={SPRING} />
      <motion.path d={ok ? 'M6 10.4l2.8 2.8L14 7.6' : 'M7 7l6 6M13 7l-6 6'} fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 0.28, delay: 0.08, ease: [0.23, 1, 0.32, 1] }} />
    </svg>
  )
}

const STATUS_TEXT = { running: 'Working', done: 'Done', failed: 'Failed', needs_confirmation: 'Waiting for your OK', cancelled: 'Cancelled' }

function ToolCard({ tool, onGone }) {
  const [collapsed, setCollapsed] = useState(false)
  const { id, name, label, status, detail } = tool
  useEffect(() => {
    setCollapsed(false)
    if (!TERMINAL.includes(status)) return undefined
    const failed = status === 'failed'
    const fold = setTimeout(() => setCollapsed(true), failed ? 9000 : 4200)
    const gone = setTimeout(() => onGone(id), failed ? 30000 : 16000)
    return () => { clearTimeout(fold); clearTimeout(gone) }
  }, [status, id, onGone])
  const Icon = toolIcon(name)
  const text = label || (name || 'Working').replace(/_/g, ' ')
  const showDetail = !collapsed && detail && (status === 'failed' || status === 'done')
  return (
    <motion.li
      layout
      className={`lv-tool is-${status} ${collapsed ? 'is-collapsed' : ''}`}
      initial={{ opacity: 0, y: -12, scale: 0.94 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, scale: 0.96, transition: { duration: 0.16 } }}
      transition={SPRING}
      title={collapsed ? `${text}: ${STATUS_TEXT[status] || status}${detail ? `. ${detail}` : ''}` : undefined}
      data-status={status}
    >
      <span className="lv-tool-icon"><Icon size={16} aria-hidden="true" /></span>
      {!collapsed && (
        <span className="lv-tool-body">
          <span className="lv-tool-label">{text}</span>
          <span className="lv-tool-state">{status === 'needs_confirmation' ? 'Waiting for your OK' : STATUS_TEXT[status] || status}</span>
          {showDetail && <span className="lv-tool-detail">{detail}</span>}
        </span>
      )}
      <StatusGlyph status={status} />
      {collapsed && <span className="lv-sr">{`${text}: ${STATUS_TEXT[status] || status}`}</span>}
    </motion.li>
  )
}

/** Tool calls as spring-in chips. They fold to an icon a few seconds after finishing and fade out later. */
export default function ToolActivity({ tools = [] }) {
  const [gone, setGone] = useState(() => new Set())
  const hide = React.useCallback(id => setGone(prev => (prev.has(id) ? prev : new Set(prev).add(id))), [])
  const visible = (tools || []).filter(tool => tool && !gone.has(tool.id)).slice(-4)
  return (
    <ul className="lv-tools" aria-label="What Aiden is doing" aria-live="polite">
      <AnimatePresence initial={false}>
        {visible.map(tool => <ToolCard key={tool.id} tool={tool} onGone={hide} />)}
      </AnimatePresence>
    </ul>
  )
}
