import React, { useState, useEffect, useRef, useCallback, useMemo, lazy, Suspense } from 'react'
import { MessageSquare, Waves, Radio, Plus, History, Settings, Activity, Monitor, X, Check, Fan, Zap } from 'lucide-react'
import { Toaster, toast } from 'react-hot-toast'
import ChatInterface from './components/chat/ChatInterface'
import DesktopTitlebar from './components/layout/DesktopTitlebar'
import TimerDisplay, { cancelScheduledAction } from './components/TimerDisplay'
import RemoteConfirm from './components/RemoteConfirm'
import SystemStats from './components/system/SystemStats'
import SmartDeviceCard from './components/smart-home/SmartDeviceCard'
import BoosterCard from './components/booster/BoosterCard'
import useWebSocket from './hooks/useWebSocket'
import { applyTheme, applySurface } from './hooks/useTheme'
import api from './lib/api'
import {
  DEFAULT_DESKTOP_SETTINGS,
  desktopActions,
  ensureBackendOrigin,
  isDesktopApp,
  onDesktopEvent,
} from './lib/desktop'
const SettingsDialog = lazy(() => import('./components/settings/SettingsDialog'))
const LivePage = lazy(() => import('./components/live/LivePage'))
const BoosterPage = lazy(() => import('./components/booster/BoosterPage'))
const ConversationHistory = lazy(() => import('./components/chat/ConversationHistory'))
const FirstRunWizard = lazy(() => import('./components/onboarding/FirstRunWizard'))

function App() {
  const desktop = isDesktopApp()
  const [mode, setMode] = useState('chat')
  const [panel, setPanel] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [settingsSection, setSettingsSection] = useState(null)
  const [showHistory, setShowHistory] = useState(false)
  const [messages, setMessages] = useState([])
  const [timers, setTimers] = useState([])
  const [resetting, setResetting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [session, setSession] = useState(0)
  const [liveActive, setLiveActive] = useState(false)
  const [boosterActive, setBoosterActive] = useState(false)
  const [maximized, setMaximized] = useState(false)
  const [desktopSettings, setDesktopSettings] = useState(DEFAULT_DESKTOP_SETTINGS)
  const [setupState, setSetupState] = useState(null)
  const seen = useRef(0)
  const notificationsRef = useRef(true)
  const prevBoosterActiveRef = useRef(null)
  const { connected, messages: incoming, voiceActivity, systemMetrics, deviceUpdates, speakingText,
    timerUpdates, timerStates, boosterUpdate, confirmations, dismissConfirmation, audioBlocked, audioError, unlockAudio, resumeAudio, audioEnabled, toggleAudio, sendMessage } = useWebSocket()

  useEffect(() => {
    notificationsRef.current = Boolean(desktopSettings.desktop_notifications)
  }, [desktopSettings.desktop_notifications])

  useEffect(() => {
    if (boosterUpdate && typeof boosterUpdate.active === 'boolean') {
      const prev = prevBoosterActiveRef.current
      prevBoosterActiveRef.current = boosterUpdate.active
      setBoosterActive(boosterUpdate.active)
      if (desktop && notificationsRef.current && prev !== null && prev !== boosterUpdate.active) {
        if (boosterUpdate.active) {
          toast.success(boosterUpdate.trigger ? `Game Booster active (${boosterUpdate.trigger})` : 'Game Booster active')
        } else {
          toast.success('Game Booster restored apps')
        }
      }
    }
  }, [boosterUpdate, desktop])

  useEffect(() => {
    if (!desktop) return undefined
    let active = true
    Promise.all([
      desktopActions.getSettings().catch(() => null),
      desktopActions.getInfo().catch(() => null),
      ensureBackendOrigin().catch(() => null),
    ]).then(([saved, info]) => {
      if (!active) return
      if (saved) {
        setDesktopSettings((prev) => ({ ...prev, ...saved }))
        if (saved.theme) applyTheme(saved.theme, { persist: false })
        if (saved.surface) applySurface(saved.surface, { persist: false })
      }
      if (info && typeof info.maximized === 'boolean') setMaximized(info.maximized)
    })

    const unlisten = onDesktopEvent((detail) => {
      if (detail.type === 'open-settings') {
        setSettingsSection(detail.section || 'application')
        setShowSettings(true)
      } else if (detail.type === 'open-mode' && detail.mode) {
        setMode(detail.mode)
        setPanel(false)
      } else if (detail.type === 'window-state' && typeof detail.maximized === 'boolean') {
        setMaximized(detail.maximized)
      } else if (detail.type === 'settings-updated' && detail.settings) {
        setDesktopSettings((prev) => ({ ...prev, ...detail.settings }))
        if (detail.settings.theme) applyTheme(detail.settings.theme, { persist: false })
        if (detail.settings.surface) applySurface(detail.settings.surface, { persist: false })
      } else if (detail.type === 'tray-notice' && detail.message && notificationsRef.current) {
        if (detail.level === 'error') toast.error(detail.message)
        else toast.success(detail.message)
      }
    })

    const preventDrop = (event) => {
      event.preventDefault()
    }
    const handleContextMenu = (event) => {
      const target = event.target
      if (
        target instanceof HTMLElement &&
        target.closest('input, textarea, [contenteditable="true"], .message-content, .history-preview')
      ) {
        return
      }
      event.preventDefault()
    }
    window.addEventListener('dragover', preventDrop)
    window.addEventListener('drop', preventDrop)
    window.addEventListener('contextmenu', handleContextMenu)

    return () => {
      active = false
      unlisten()
      window.removeEventListener('dragover', preventDrop)
      window.removeEventListener('drop', preventDrop)
      window.removeEventListener('contextmenu', handleContextMenu)
    }
  }, [desktop])

  useEffect(() => {
    if (!connected || typeof api.getSetupStatus !== 'function') return
    let active = true
    api.getSetupStatus()
      .then((status) => {
        if (!active) return
        if (status?.setup_required) setSetupState(status)
        else setSetupState(null)
      })
      .catch(() => {})
    return () => { active = false }
  }, [connected])

  useEffect(() => {
    const fresh = incoming.slice(seen.current)
    seen.current = incoming.length
    if (fresh.length) setMessages(previous => {
      const next = [...previous]
      // A scheduled_command row is shown by its own live card instead.
      fresh.filter(message => message.role !== 'action' || message.action?.type !== 'scheduled_command').forEach(message => {
        const index = message.client_message_id ? next.findIndex(existing => existing.client_message_id === message.client_message_id && existing.role === message.role) : -1
        if (index >= 0) next[index] = { ...next[index], ...message, delivery: 'sent' }
        else next.push(message)
      })
      return next
    })
  }, [incoming])

  const addOutgoing = (id, content) => setMessages(previous => [...previous, { role: 'user', content, client_message_id: id, timestamp: new Date().toISOString(), delivery: 'sending' }])
  const completeOutgoing = (id, response, failed = false) => setMessages(previous => {
    const next = previous.map(message => message.client_message_id === id && message.role === 'user' ? { ...message, delivery: failed ? 'failed' : 'sent' } : message)
    if (response && !next.some(message => message.client_message_id === id && message.role === 'assistant')) next.push({ role: 'assistant', content: response, client_message_id: id, timestamp: new Date().toISOString() })
    return next
  })

  const refreshTimers = useCallback(async () => {
    try { const result = await api.getActiveTimers(); if (result.success) setTimers(result.timers || []) }
    catch { /* Refresh on the next server event. */ }
  }, [])

  useEffect(() => { if (connected) refreshTimers() }, [connected, timerUpdates, refreshTimers])

  // Latest known state of every timer: live events win over the active list.
  const timerLookup = useMemo(() => ({ ...Object.fromEntries(timers.map(timer => [timer.id, timer])), ...timerStates }), [timers, timerStates])
  const cancelTimer = useCallback(id => cancelScheduledAction(id, refreshTimers), [refreshTimers])

  const working = busy || ['processing', 'listening', 'speaking'].includes(voiceActivity?.status)

  const newConversation = useCallback(async () => {
    setResetting(true)
    try {
      await api.newConversation()
      seen.current = incoming.length
      setMessages([]); setSession(value => value + 1); setMode('chat'); toast.success('New conversation ready')
    } catch (error) { toast.error(error.message || 'Could not start a conversation') }
    finally { setResetting(false) }
  }, [incoming.length])

  const updateDesktopPref = useCallback(async (key, value) => {
    setDesktopSettings((prev) => ({ ...prev, [key]: value }))
    try {
      if (desktop) await desktopActions.saveSettings({ [key]: value })
      if (typeof api.updateDesktopSettings === 'function') {
        await api.updateDesktopSettings({ [key]: value })
      }
    } catch {
      // Keep UI responsive; backend sync will retry when available.
    }
  }, [desktop])

  useEffect(() => {
    if (!desktop) return undefined
    const onKeyDown = (event) => {
      if (!event.ctrlKey || event.altKey || setupState?.setup_required) return
      const key = event.key.toLowerCase()
      if (key === ',') {
        event.preventDefault()
        setSettingsSection(null)
        setShowSettings(true)
      } else if (key === 'b') {
        event.preventDefault()
        void updateDesktopPref('compact_sidebar', !desktopSettings.compact_sidebar)
      } else if (key === '1') {
        event.preventDefault(); setMode('chat'); setPanel(false)
      } else if (key === '2') {
        event.preventDefault(); setMode('voice'); setPanel(false)
      } else if (key === '3') {
        event.preventDefault(); setMode('live'); setPanel(false)
      } else if (key === '4') {
        event.preventDefault(); setMode('booster'); setPanel(false)
      } else if (key === 'h') {
        event.preventDefault(); setShowHistory((v) => !v)
      } else if (key === 'n' && !showSettings && connected && !resetting && !working) {
        event.preventDefault(); void newConversation()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [desktop, setupState?.setup_required, showSettings, desktopSettings.compact_sidebar, updateDesktopPref, connected, resetting, working, newConversation])

  const selectConversation = async conversation => {
    if (busy || ['processing', 'listening', 'speaking'].includes(voiceActivity?.status)) {
      toast.error('Wait for Aiden to finish the current request')
      return
    }
    try {
      const result = await api.resumeConversation(conversation.id)
      setMessages(result.messages || result.conversation?.messages || [])
      setSession(value => value + 1); setMode('chat')
    } catch (error) { toast.error(error.message) }
  }

  const showMode = next => { setMode(next); setPanel(false) }
  const openSettings = (section = null) => { setSettingsSection(section); setShowSettings(true) }
  const compactSidebar = desktop && Boolean(desktopSettings.compact_sidebar)

  const appClassName = [
    'aiden-app',
    desktop ? 'desktop-app' : '',
    desktop && maximized ? 'desktop-maximized' : '',
    compactSidebar ? 'sidebar-compact' : '',
  ].filter(Boolean).join(' ')

  return (
    <div className={appClassName}>
      <a className="skip-link" href="#conversation">Skip to conversation</a>
      <DesktopTitlebar
        mode={mode}
        connected={connected}
        voiceStatus={voiceActivity?.status || 'idle'}
        boosterActive={boosterActive}
        panelOpen={panel}
        onTogglePanel={() => setPanel((v) => !v)}
        onOpenSettings={() => openSettings(null)}
        maximized={maximized}
        compactSidebar={compactSidebar}
        onToggleCompactSidebar={() => void updateDesktopPref('compact_sidebar', !compactSidebar)}
        alwaysOnTop={Boolean(desktopSettings.always_on_top)}
        onToggleAlwaysOnTop={() => void updateDesktopPref('always_on_top', !desktopSettings.always_on_top)}
        minimizeToTrayOnClose={Boolean(desktopSettings.minimize_to_tray_on_close)}
      />
      <Toaster position="top-center" toastOptions={{ className: 'aiden-toast', duration: 2800, success: { icon: <Check size={18} className="toast-success-icon" aria-hidden="true" /> }, error: { icon: <X size={18} className="toast-error-icon" aria-hidden="true" /> }, style: { background: 'var(--panel-bg)', color: 'var(--ink)', border: '1px solid var(--theme-line)' } }} />
      <RemoteConfirm confirmations={confirmations} onDone={dismissConfirmation} />
      <div className="aiden-shell-body">
        <aside className="workspace-nav" aria-label="Workspace">
          <a className="brand" href="#conversation" title="Aiden"><span className="brand-symbol">a</span><span className="brand-wordmark">aiden<span className="brand-caption">YOUR PERSONAL ASSISTANT</span></span></a>
          <button className="new-chat" onClick={newConversation} disabled={!connected || resetting || working} title={!connected ? 'Connect your PC to start a conversation' : working ? 'Wait for the current reply to finish' : 'Start a new conversation (Ctrl+N)'}><Plus size={18} /><span className="nav-text">{resetting ? 'Starting…' : 'New conversation'}</span><span className="nav-arrow">↗</span></button>
          <p className="nav-label">Workspace</p>
          <nav>
            <button className={mode === 'chat' ? 'selected' : ''} onClick={() => setMode('chat')} title="Conversation (Ctrl+1)"><MessageSquare size={18} /><span className="nav-text">Conversation</span></button>
            <button className={mode === 'voice' ? 'selected' : ''} onClick={() => setMode('voice')} title="Voice studio (Ctrl+2)"><Waves size={18} /><span className="nav-text">Voice studio</span></button>
            <button className={`nav-live ${mode === 'live' ? 'selected' : ''}`} onClick={() => setMode('live')} aria-current={mode === 'live' ? 'page' : undefined} title="Live (Ctrl+3)"><Radio size={18} /><span className="nav-text">Live</span>{liveActive ? <><span className="nav-live-dot" aria-hidden="true" /><span className="sr-only"> session running</span></> : <span className="nav-tag">NEW</span>}</button>
            <button className={`nav-live ${mode === 'booster' ? 'selected' : ''}`} onClick={() => setMode('booster')} aria-current={mode === 'booster' ? 'page' : undefined} title="Game Booster (Ctrl+4)"><Zap size={18} /><span className="nav-text">Booster</span>{boosterActive ? <><span className="nav-live-dot" aria-hidden="true" /><span className="sr-only"> boost active</span></> : null}</button>
            <button onClick={() => setShowHistory(true)} title="History (Ctrl+H)"><History size={18} /><span className="nav-text">History</span></button>
            <button className={panel ? 'selected' : ''} onClick={() => setPanel(!panel)} aria-expanded={panel} title="PC & devices"><Activity size={18} /><span className="nav-text">PC & devices</span></button>
          </nav>
          <div className="nav-note"><span className="small-wave">∿</span><p>A little less clicking.<br />A little more doing.</p></div>
          <div className="nav-footer"><div className="host-connection"><Monitor size={18} /><div className="nav-text">Your computer<small><i className={connected ? 'status-dot online' : 'status-dot'} />{connected ? 'Connected to Aiden' : 'Waiting for connection'}</small></div></div><button onClick={() => openSettings(null)} title="Settings (Ctrl+,)"><Settings size={18} /><span className="nav-text">Settings</span></button></div>
        </aside>
        <div className="workspace-main">
          <header className="workspace-header"><div><span className="mobile-brand">aiden / </span>{mode === 'voice' ? 'Voice studio' : mode === 'live' ? 'Live' : mode === 'booster' ? 'Game Booster' : 'Conversation'}<span className="header-divider">/</span><span className="header-muted">Your everyday, assisted</span></div><div className="header-actions"><span className={`connection-pill ${connected ? 'connected' : ''}`}><i className="status-dot" />{connected ? 'PC connected' : 'PC offline'}</span><button className={`icon-button ${panel ? 'selected' : ''}`} aria-label="Toggle PC and devices" aria-expanded={panel} onClick={() => setPanel(!panel)}><Activity size={19} /></button></div></header>
          <TimerDisplay timers={timers} onTimerUpdate={refreshTimers} />
          <main id="conversation" className="conversation-workspace desktop-view" style={(mode === 'live' || mode === 'booster') ? { display: 'none' } : undefined}><ChatInterface key={session} messages={messages} connected={connected} voiceActivity={voiceActivity} speakingText={speakingText} mode={(mode === 'live' || mode === 'booster') ? 'chat' : mode} setMode={setMode} onBusyChange={setBusy} onOutgoing={addOutgoing} onCompleted={completeOutgoing} audioBlocked={audioBlocked} audioError={audioError} unlockAudio={unlockAudio} resumeAudio={resumeAudio} audioEnabled={audioEnabled} toggleAudio={toggleAudio} sendMessage={sendMessage} timerLookup={timerLookup} onCancelTimer={cancelTimer} /></main>
          {mode === 'live' && <main id="live" className="conversation-workspace desktop-view"><Suspense fallback={<div className="dialog-loading" role="status">Opening Live…</div>}><LivePage onLiveChange={setLiveActive} /></Suspense></main>}
          {mode === 'booster' && <main id="booster" className="conversation-workspace desktop-view"><Suspense fallback={<div className="dialog-loading" role="status">Opening Game Booster…</div>}><BoosterPage connected={connected} boosterUpdate={boosterUpdate} onActiveChange={setBoosterActive} /></Suspense></main>}
          <nav className="mobile-nav" aria-label="Mobile workspace"><button className={mode === 'chat' && !panel ? 'selected' : ''} onClick={() => showMode('chat')}><MessageSquare size={20} />Chat</button><button className={mode === 'voice' && !panel ? 'selected' : ''} onClick={() => showMode('voice')}><Waves size={20} />Voice</button><button className={`nav-live ${mode === 'live' && !panel ? 'selected' : ''}`} onClick={() => showMode('live')} aria-current={mode === 'live' ? 'page' : undefined}><Radio size={20} />Live{liveActive && <span className="nav-live-dot" aria-hidden="true" />}</button><button className={`nav-live ${mode === 'booster' && !panel ? 'selected' : ''}`} onClick={() => showMode('booster')} aria-current={mode === 'booster' ? 'page' : undefined}><Zap size={20} />Boost{boosterActive && <span className="nav-live-dot" aria-hidden="true" />}</button><button className={panel ? 'selected' : ''} onClick={() => setPanel(!panel)} aria-expanded={panel}><Fan size={20} />Devices</button><button onClick={() => setShowHistory(true)}><History size={20} />History</button><button onClick={() => openSettings(null)}><Settings size={20} />Settings</button></nav>
        </div>
        {panel && <aside className="device-panel" aria-label="PC and devices"><div className="panel-heading"><div><p className="eyebrow">CONNECTED WORKSPACE</p><h2>PC & smart home</h2></div><button className="icon-button" aria-label="Close PC and devices" onClick={() => setPanel(false)}><X size={20} /></button></div><p className="panel-description">Live readings. A little more control.</p><BoosterCard connected={connected} boosterUpdate={boosterUpdate} onOpenBooster={() => showMode('booster')} /><SystemStats connected={connected} systemMetrics={systemMetrics} /><SmartDeviceCard connected={connected} deviceUpdates={deviceUpdates} /><div className="remote-note"><Monitor size={20} /><p>Here or on your phone.<small>Your requests run on this PC. Voice replies play on the device you’re using.</small></p></div></aside>}
      </div>
      <Suspense fallback={<div className="dialog-loading" role="status">Opening…</div>}>
        {showSettings && (
          <SettingsDialog
            open={showSettings}
            onOpenChange={(nextOpen) => {
              setShowSettings(nextOpen)
              if (!nextOpen) setSettingsSection(null)
            }}
            initialSection={settingsSection}
            onDesktopSettingsChange={(next) => setDesktopSettings((prev) => ({ ...prev, ...next }))}
          />
        )}
        {showHistory && <ConversationHistory isOpen={showHistory} onClose={() => setShowHistory(false)} onSelectConversation={selectConversation} />}
        {setupState?.setup_required && (
          <FirstRunWizard
            missingKeys={setupState.missing_keys}
            dataDir={setupState.data_dir}
            voskPresent={setupState.vosk_present}
            onComplete={() => setSetupState(null)}
          />
        )}
      </Suspense>
    </div>
  )
}
export default App
