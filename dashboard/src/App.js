import React, { useState, useEffect, useRef, lazy, Suspense } from 'react'
import { MessageSquare, Waves, Radio, Plus, History, Settings, Activity, Monitor, X, Check, Fan, Zap } from 'lucide-react'
import { Toaster, toast } from 'react-hot-toast'
import ChatInterface from './components/chat/ChatInterface'
import TimerDisplay from './components/TimerDisplay'
import RemoteConfirm from './components/RemoteConfirm'
import SystemStats from './components/system/SystemStats'
import SmartDeviceCard from './components/smart-home/SmartDeviceCard'
import BoosterCard from './components/booster/BoosterCard'
import useWebSocket from './hooks/useWebSocket'
import api from './lib/api'
const SettingsDialog = lazy(() => import('./components/settings/SettingsDialog'))
const LivePage = lazy(() => import('./components/live/LivePage'))
const BoosterPage = lazy(() => import('./components/booster/BoosterPage'))
const ConversationHistory = lazy(() => import('./components/chat/ConversationHistory'))

function App() {
  const [mode, setMode] = useState('chat')
  const [panel, setPanel] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const [messages, setMessages] = useState([])
  const [timers, setTimers] = useState([])
  const [resetting, setResetting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [session, setSession] = useState(0)
  const [liveActive, setLiveActive] = useState(false)
  const [boosterActive, setBoosterActive] = useState(false)
  const seen = useRef(0)
  const { connected, messages: incoming, voiceActivity, systemMetrics, deviceUpdates, speakingText,
    timerUpdates, boosterUpdate, confirmations, dismissConfirmation, audioBlocked, audioError, unlockAudio, resumeAudio, audioEnabled, toggleAudio, sendMessage } = useWebSocket()
  useEffect(() => {
    if (boosterUpdate && typeof boosterUpdate.active === 'boolean') setBoosterActive(boosterUpdate.active)
  }, [boosterUpdate])
  useEffect(() => {
    const fresh = incoming.slice(seen.current)
    seen.current = incoming.length
    if (fresh.length) setMessages(previous => {
      const next = [...previous]
      fresh.filter(message => message.role !== 'action').forEach(message => {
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
  const refreshTimers = async () => {
    try { const result = await api.getActiveTimers(); if (result.success) setTimers(result.timers || []) }
    catch { /* Refresh on the next server event. */ }
  }
  useEffect(() => { if (connected) refreshTimers() }, [connected, timerUpdates])
  const newConversation = async () => {
    setResetting(true)
    try {
      await api.newConversation()
      seen.current = incoming.length
      setMessages([]); setSession(value => value + 1); setMode('chat'); toast.success('New conversation ready')
    } catch (error) { toast.error(error.message || 'Could not start a conversation') }
    finally { setResetting(false) }
  }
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
  const working = busy || ['processing', 'listening', 'speaking'].includes(voiceActivity?.status)
  return (
    <div className="aiden-app">
      <a className="skip-link" href="#conversation">Skip to conversation</a>
      <Toaster position="top-center" toastOptions={{ className: 'aiden-toast', duration: 2800, success: { icon: <Check size={18} className="toast-success-icon" aria-hidden="true" /> }, error: { icon: <X size={18} className="toast-error-icon" aria-hidden="true" /> }, style: { background: 'var(--panel-bg)', color: 'var(--ink)', border: '1px solid var(--theme-line)' } }} />
      <RemoteConfirm confirmations={confirmations} onDone={dismissConfirmation} />
      <aside className="workspace-nav" aria-label="Workspace">
        <a className="brand" href="#conversation"><span className="brand-symbol">a</span><span>aiden<span className="brand-caption">YOUR PERSONAL ASSISTANT</span></span></a>
        <button className="new-chat" onClick={newConversation} disabled={!connected || resetting || working} title={!connected ? 'Connect your PC to start a conversation' : working ? 'Wait for the current reply to finish' : 'Start a new conversation'}><Plus size={18} />{resetting ? 'Starting…' : 'New conversation'}<span>↗</span></button>
        <p className="nav-label">Workspace</p>
        <nav>
          <button className={mode === 'chat' ? 'selected' : ''} onClick={() => setMode('chat')}><MessageSquare size={18} />Conversation</button>
          <button className={mode === 'voice' ? 'selected' : ''} onClick={() => setMode('voice')}><Waves size={18} />Voice studio</button>
          <button className={`nav-live ${mode === 'live' ? 'selected' : ''}`} onClick={() => setMode('live')} aria-current={mode === 'live' ? 'page' : undefined}><Radio size={18} />Live{liveActive ? <><span className="nav-live-dot" aria-hidden="true" /><span className="sr-only"> session running</span></> : <span className="nav-tag">NEW</span>}</button>
          <button className={`nav-live ${mode === 'booster' ? 'selected' : ''}`} onClick={() => setMode('booster')} aria-current={mode === 'booster' ? 'page' : undefined}><Zap size={18} />Booster{boosterActive ? <><span className="nav-live-dot" aria-hidden="true" /><span className="sr-only"> boost active</span></> : null}</button>
          <button onClick={() => setShowHistory(true)}><History size={18} />History</button>
          <button className={panel ? 'selected' : ''} onClick={() => setPanel(!panel)} aria-expanded={panel}><Activity size={18} />PC & devices</button>
        </nav>
        <div className="nav-note"><span className="small-wave">∿</span><p>A little less clicking.<br />A little more doing.</p></div>
        <div className="nav-footer"><div className="host-connection"><Monitor size={18} /><div>Your computer<small><i className={connected ? 'status-dot online' : 'status-dot'} />{connected ? 'Connected to Aiden' : 'Waiting for connection'}</small></div></div><button onClick={() => setShowSettings(true)}><Settings size={18} />Settings</button></div>
      </aside>
      <div className="workspace-main">
        <header className="workspace-header"><div><span className="mobile-brand">aiden / </span>{mode === 'voice' ? 'Voice studio' : mode === 'live' ? 'Live' : mode === 'booster' ? 'Game Booster' : 'Conversation'}<span className="header-divider">/</span><span className="header-muted">Your everyday, assisted</span></div><div className="header-actions"><span className={`connection-pill ${connected ? 'connected' : ''}`}><i className="status-dot" />{connected ? 'PC connected' : 'PC offline'}</span><button className={`icon-button ${panel ? 'selected' : ''}`} aria-label="Toggle PC and devices" aria-expanded={panel} onClick={() => setPanel(!panel)}><Activity size={19} /></button></div></header>
        <TimerDisplay timers={timers} onTimerUpdate={refreshTimers} />
        <main id="conversation" className="conversation-workspace" style={(mode === 'live' || mode === 'booster') ? { display: 'none' } : undefined}><ChatInterface key={session} messages={messages} connected={connected} voiceActivity={voiceActivity} speakingText={speakingText} mode={(mode === 'live' || mode === 'booster') ? 'chat' : mode} setMode={setMode} onBusyChange={setBusy} onOutgoing={addOutgoing} onCompleted={completeOutgoing} audioBlocked={audioBlocked} audioError={audioError} unlockAudio={unlockAudio} resumeAudio={resumeAudio} audioEnabled={audioEnabled} toggleAudio={toggleAudio} sendMessage={sendMessage} /></main>
        {mode === 'live' && <main id="live" className="conversation-workspace"><Suspense fallback={<div className="dialog-loading" role="status">Opening Live…</div>}><LivePage onLiveChange={setLiveActive} /></Suspense></main>}
        {mode === 'booster' && <main id="booster" className="conversation-workspace"><Suspense fallback={<div className="dialog-loading" role="status">Opening Game Booster…</div>}><BoosterPage connected={connected} boosterUpdate={boosterUpdate} onActiveChange={setBoosterActive} /></Suspense></main>}
        <nav className="mobile-nav" aria-label="Mobile workspace"><button className={mode === 'chat' && !panel ? 'selected' : ''} onClick={() => showMode('chat')}><MessageSquare size={20} />Chat</button><button className={mode === 'voice' && !panel ? 'selected' : ''} onClick={() => showMode('voice')}><Waves size={20} />Voice</button><button className={`nav-live ${mode === 'live' && !panel ? 'selected' : ''}`} onClick={() => showMode('live')} aria-current={mode === 'live' ? 'page' : undefined}><Radio size={20} />Live{liveActive && <span className="nav-live-dot" aria-hidden="true" />}</button><button className={`nav-live ${mode === 'booster' && !panel ? 'selected' : ''}`} onClick={() => showMode('booster')} aria-current={mode === 'booster' ? 'page' : undefined}><Zap size={20} />Boost{boosterActive && <span className="nav-live-dot" aria-hidden="true" />}</button><button className={panel ? 'selected' : ''} onClick={() => setPanel(!panel)} aria-expanded={panel}><Fan size={20} />Devices</button><button onClick={() => setShowHistory(true)}><History size={20} />History</button><button onClick={() => setShowSettings(true)}><Settings size={20} />Settings</button></nav>
      </div>
      {panel && <aside className="device-panel" aria-label="PC and devices"><div className="panel-heading"><div><p className="eyebrow">CONNECTED WORKSPACE</p><h2>PC & smart home</h2></div><button className="icon-button" aria-label="Close PC and devices" onClick={() => setPanel(false)}><X size={20} /></button></div><p className="panel-description">Live readings. A little more control.</p><BoosterCard connected={connected} boosterUpdate={boosterUpdate} onOpenBooster={() => showMode('booster')} /><SystemStats connected={connected} systemMetrics={systemMetrics} /><SmartDeviceCard connected={connected} deviceUpdates={deviceUpdates} /><div className="remote-note"><Monitor size={20} /><p>Here or on your phone.<small>Your requests run on this PC. Voice replies play on the device you’re using.</small></p></div></aside>}
      <Suspense fallback={<div className="dialog-loading" role="status">Opening…</div>}>{showSettings && <SettingsDialog open={showSettings} onOpenChange={setShowSettings} />}{showHistory && <ConversationHistory isOpen={showHistory} onClose={() => setShowHistory(false)} onSelectConversation={selectConversation} />}</Suspense>
    </div>
  )
}
export default App
