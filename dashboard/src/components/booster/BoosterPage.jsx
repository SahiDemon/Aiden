import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import {
  Zap, RotateCcw, Moon, Power, Leaf, Shield, Search, RefreshCw,
  Gamepad2, Layers, Plus, Trash2, Sparkles, Check, Radar, Cpu, Save,
  SlidersHorizontal, AlertTriangle, Server, BatteryCharging, X, ShieldCheck, Pencil
} from 'lucide-react'
import { toast } from 'react-hot-toast'
import api from '../../lib/api'
import { desktopActions, isDesktopApp } from '../../lib/desktop'
import ProfileEditor from './ProfileEditor'
import BoostSummary from './BoostSummary'
import './booster.css'

const GAUGE_RADIUS = 46
const GAUGE_CIRCUMFERENCE = 2 * Math.PI * GAUGE_RADIUS

const formatRam = mb => {
  if (!mb || mb <= 0) return '0 MB'
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`
  return `${Math.round(mb)} MB`
}

const MEMORY_CLEAN_TOGGLES = [
  { key: 'memory_clean_on_boost', title: 'Clean memory on Boost', desc: 'Run a memory clean after every Boost.' },
  { key: 'memory_clean_working_sets', title: 'Trim background apps', desc: 'Empties background apps\' working sets, one process at a time; never the foreground game.' },
  { key: 'memory_clean_file_cache', title: 'System file cache', desc: 'Flushes Windows\' file cache. Files reload from disk when needed.' },
  { key: 'memory_clean_modified', title: 'Modified page list', desc: 'Writes pending changed pages to disk so they can be reused.' },
  { key: 'memory_clean_purge_standby', title: 'Standby lists', desc: 'Drops cached pages Windows kept in RAM (low-priority first, then all).' },
  { key: 'memory_clean_combine', title: 'Combine memory lists', desc: 'Merges identical memory pages.' },
  { key: 'memory_clean_registry', title: 'Registry cache', desc: 'Flushes the registry hive cache.' },
]

const ACTION_META = {
  keep: { label: 'Keep', icon: Shield },
  eco: { label: 'Eco', icon: Leaf },
  suspend: { label: 'Sleep', icon: Moon },
  close: { label: 'Close', icon: Power },
}

// An app Aiden couldn't put back: says why, and offers Retry / Retry as admin / Dismiss.
function PendingChip({ app, busy, adminLabel, onRetry, onAdmin, onDismiss }) {
  const verb = app.action === 'suspended' ? 'Wake' : app.action === 'service' ? 'Start' : 'Relaunch'
  return (
    <div className="booster-managed-chip is-failed">
      <div style={{ minWidth: 0 }}>
        <strong>{app.display_name}</strong>
        <span title={app.restore_error}>Couldn't {verb.toLowerCase()}: {app.restore_error || 'unknown error'}</span>
      </div>
      <div className="booster-chip-actions">
        {app.needs_admin ? (
          <button className="booster-wake-btn" onClick={onAdmin} disabled={busy}>
            <ShieldCheck size={12} className={busy ? 'booster-spin' : ''} />
            {adminLabel}
          </button>
        ) : (
          <button className="booster-wake-btn" onClick={onRetry} disabled={busy}>
            <RotateCcw size={12} className={busy ? 'booster-spin' : ''} />
            {verb}
          </button>
        )}
        <button className="booster-wake-btn ghost" onClick={onDismiss} disabled={busy} aria-label={`Dismiss ${app.display_name}`}>
          <X size={12} />
          Dismiss
        </button>
      </div>
    </div>
  )
}

export default function BoosterPage({ connected, boosterUpdate, onActiveChange }) {
  const [subTab, setSubTab] = useState('apps')
  const [status, setStatus] = useState(null)
  const [apps, setApps] = useState([])
  const [profiles, setProfiles] = useState([])
  const [activeProfileId, setActiveProfileId] = useState('gaming')
  const [watchedGames, setWatchedGames] = useState([])
  const [discoveredGames, setDiscoveredGames] = useState([])
  const [services, setServices] = useState([])
  const [protectedExtras, setProtectedExtras] = useState([])
  const [newProtectedExe, setNewProtectedExe] = useState('')
  const [draftRules, setDraftRules] = useState({})
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [wakingKey, setWakingKey] = useState(null)
  const [cleaning, setCleaning] = useState(false)
  const [editor, setEditor] = useState(null) // profile being edited in the modal
  const [editorExe, setEditorExe] = useState('')
  const [editorAction, setEditorAction] = useState('close')

  // New custom profile form
  const [showNewProfile, setShowNewProfile] = useState(false)
  const [newProfileName, setNewProfileName] = useState('')
  const [newProfileDesc, setNewProfileDesc] = useState('')

  // Custom watched game form
  const [customGameName, setCustomGameName] = useState('')
  const [customGameExe, setCustomGameExe] = useState('')

  // resetDraft: replace the in-page rule edits with the saved profile's rules. Background refreshes (after a
  // boost, a memory clean, a manual refresh) must NOT do that, or unsaved edits and "Keep this time" choices are lost.
  const loadedProfileRef = useRef(null)
  const loadAll = useCallback(async (quiet = false, resetDraft = !quiet) => {
    if (!quiet) setLoading(true)
    try {
      const [statusRes, appsRes, profilesRes, gamesRes, servicesRes] = await Promise.all([
        api.getBoosterStatus(),
        api.getBoosterApps(false),
        api.getBoosterProfiles(),
        api.getWatchedGames(),
        api.getBoosterServices().catch(() => ({ services: [] })),
      ])
      setStatus(statusRes)
      onActiveChange?.(Boolean(statusRes?.active))
      setProtectedExtras(statusRes?.protected_extras || [])
      setServices(servicesRes?.services || [])
      setApps(appsRes?.apps || [])
      const list = profilesRes?.profiles || []
      setProfiles(list)
      const currentId = profilesRes?.active_profile_id || statusRes?.active_profile_id || 'gaming'
      setActiveProfileId(currentId)
      const currentProfile = list.find(p => p.id === currentId)
      if (resetDraft || loadedProfileRef.current !== currentId) {
        setDraftRules({ ...(currentProfile?.app_rules || {}) })
      }
      loadedProfileRef.current = currentId
      setWatchedGames(gamesRes?.games || [])
    } catch (error) {
      if (!quiet) toast.error(error.message || 'Could not load Game Booster')
    } finally {
      if (!quiet) setLoading(false)
    }
  }, [onActiveChange])

  useEffect(() => {
    if (connected) loadAll(false)
  }, [connected, loadAll])

  // Real-time WebSocket updates from voice, tray, or Auto-Boost watcher.
  useEffect(() => {
    if (!boosterUpdate) return
    setStatus(prev => ({ ...(prev || {}), ...boosterUpdate }))
    onActiveChange?.(Boolean(boosterUpdate.active))
    api.getBoosterApps(false).then(res => setApps(res?.apps || [])).catch(() => {})
  }, [boosterUpdate, onActiveChange])

  const activeProfile = useMemo(
    () => profiles.find(p => p.id === activeProfileId) || profiles[0],
    [profiles, activeProfileId]
  )

  const isActive = Boolean(status?.active)
  const session = status?.session
  const managedApps = useMemo(
    () => (session?.apps || []).filter(a => !a.restored),
    [session]
  )
  const skippedApps = useMemo(
    () => session?.skipped || [],
    [session]
  )
  const pendingApps = status?.pending_restore || []
  const elevated = Boolean(status?.elevated)
  const adminLabel = elevated ? 'Retry' : 'Retry as admin'
  const busyKey = key => wakingKey === key || wakingKey === '__admin__'

  // What the last boost really did, versus what the profile asked for (honest banner + Apply changes).
  const lastApply = session?.last_apply || null
  const appliedRules = useMemo(() => session?.applied_rules || {}, [session])
  const changedCount = lastApply?.changed?.length ?? 0
  const notRunning = useMemo(() => lastApply?.not_running || [], [lastApply])
  const runningKeys = useMemo(() => new Set(apps.map(a => a.key)), [apps])
  const pendingRuleKeys = useMemo(() => {
    if (!isActive) return []
    const wasNotRunning = new Set(notRunning.map(item => item.key))
    return Object.entries(draftRules)
      .filter(([key, action]) => {
        if (action === 'keep') return false
        if (appliedRules[key] !== action) return true
        // Rule was recorded at boost time but matched nothing; it is pending again once the app is running.
        return wasNotRunning.has(key) && runningKeys.has(key)
      })
      .map(([key]) => key)
  }, [isActive, draftRules, appliedRules, notRunning, runningKeys])
  const profileMismatch = isActive && Boolean(session?.profile_id) && session.profile_id !== activeProfileId
  const hasPendingChanges = pendingRuleKeys.length > 0 || profileMismatch

  const mem = status?.memory || { percent: 0, used_gb: 0, total_gb: 0, available_gb: 0 }
  const gaugeOffset = GAUGE_CIRCUMFERENCE * (1 - Math.min(100, Math.max(0, mem.percent || 0)) / 100)

  const maxAppRam = useMemo(
    () => Math.max(256, ...apps.map(a => a.memory_mb || 0)),
    [apps]
  )

  const filteredApps = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return apps
    return apps.filter(
      a => a.display_name.toLowerCase().includes(q) || a.key.includes(q) || a.category.includes(q)
    )
  }, [apps, search])

  const estimatedReclaimMb = useMemo(() => {
    return apps.reduce((sum, app) => {
      const action = draftRules[app.key] || 'keep'
      if (action === 'close' || action === 'suspend') return sum + (app.memory_mb || 0)
      return sum
    }, 0)
  }, [apps, draftRules])

  const selectedActionCounts = useMemo(() => {
    const counts = { close: 0, suspend: 0, eco: 0 }
    apps.forEach(app => {
      const action = draftRules[app.key] || 'keep'
      if (counts[action] !== undefined) counts[action] += 1
    })
    return counts
  }, [apps, draftRules])

  const setAppAction = (exeKey, action) => {
    setDraftRules(prev => {
      const next = { ...prev }
      if (action === 'keep') delete next[exeKey]
      else next[exeKey] = action
      return next
    })
  }

  const handleCleanMemory = async () => {
    setCleaning(true)
    try {
      const res = await api.cleanBoosterMemory()
      if (res?.status) setStatus(res.status)
      const noteworthy = res?.cooldown || res?.busy || (res?.needs_admin && !res?.freed_mb)
      if (noteworthy) toast.error(res?.message || 'Could not clean memory', { duration: 7000 })
      else toast.success(res?.message || 'Memory cleaned', { duration: 7000 })
      loadAll(true)
    } catch (error) {
      toast.error(error.message || 'Could not clean memory')
    } finally {
      setCleaning(false)
    }
  }

  const handleEnableAdminMode = async () => {
    toast('Windows will ask once for Administrator permission…', { duration: 4000 })
    try {
      await desktopActions.enableAdminMode()
      toast.success('Admin mode enabled. Restart Aiden to run it elevated.', { duration: 7000 })
    } catch (error) {
      toast.error(typeof error === 'string' ? error : error?.message || 'Could not enable Admin mode')
    }
  }

  const handleBoost = async () => {
    setWorking(true)
    try {
      const res = await api.triggerBoost(activeProfileId, draftRules)
      if (res?.status) {
        setStatus(res.status)
        onActiveChange?.(Boolean(res.status.active))
      }
      const nothingChanged = (res?.changed?.length || 0) === 0
      if (nothingChanged && (res?.not_running?.length || 0) > 0) toast(res?.message || 'Nothing needed changing', { duration: 7000 })
      else toast.success(res?.message || 'PC boosted!', { duration: 6000 })
      await loadAll(true)
    } catch (error) {
      toast.error(error.message || 'Boost failed')
    } finally {
      setWorking(false)
    }
  }

  // Apply an action result: take the server's status, and tell the truth about anything that failed.
  const applyResult = (res, fallback) => {
    if (res?.status) {
      setStatus(res.status)
      onActiveChange?.(Boolean(res.status.active))
    }
    const failed = (res?.failed?.length || 0) > 0 || (res?.still_failing?.length || 0) > 0 || res?.success === false
    if (failed) toast.error(res?.message || fallback, { duration: 7000 })
    else toast.success(res?.message || fallback)
    // Refresh in the background: the button must not stay on "Restoring…" while the process list reloads.
    loadAll(true)
  }

  const handleRestoreAll = async () => {
    setWorking(true)
    try {
      applyResult(await api.triggerRestore(), 'Apps restored')
    } catch (error) {
      toast.error(error.message || 'Restore failed')
    } finally {
      setWorking(false)
    }
  }

  const handleWakeSingle = async appKey => {
    setWakingKey(appKey)
    try {
      applyResult(await api.triggerRestore([appKey]), 'App restored')
    } catch (error) {
      toast.error(error.message || 'Could not restore app')
    } finally {
      setWakingKey(null)
    }
  }

  const handleRetryAdmin = async (appKeys = null) => {
    setWakingKey(appKeys?.length === 1 ? appKeys[0] : '__admin__')
    toast('Windows will ask for Administrator permission…', { duration: 4000 })
    try {
      applyResult(await api.retryBoosterAsAdmin(appKeys), 'Done as Administrator')
    } catch (error) {
      toast.error(error.message || 'Administrator retry failed')
    } finally {
      setWakingKey(null)
    }
  }

  const handleDismiss = async appKeys => {
    try {
      applyResult(await api.dismissBoosterApps(appKeys), 'Cleared')
    } catch (error) {
      toast.error(error.message || 'Could not clear')
    }
  }

  const handleSaveRulesToProfile = async () => {
    if (!activeProfile) return
    try {
      await api.upsertBoosterProfile(activeProfile.id, {
        name: activeProfile.name,
        description: activeProfile.description || '',
        switch_power_plan: activeProfile.switch_power_plan ?? true,
        power_plan_mode: activeProfile.power_plan_mode || 'high_performance',
        app_rules: draftRules,
        set_active: true,
      })
      toast.success(`Saved app rules to ${activeProfile.name}`)
      await loadAll(true, true)
    } catch (error) {
      toast.error(error.message || 'Could not save profile')
    }
  }

  const handleSelectProfile = async profile => {
    try {
      await api.activateBoosterProfile(profile.id)
      setActiveProfileId(profile.id)
      setDraftRules({ ...(profile.app_rules || {}) })
      if (isActive) toast.success(`Switched to ${profile.name}. Press Apply changes to use it for the current boost.`, { duration: 6000 })
      else toast.success(`Switched to ${profile.name}`)
    } catch (error) {
      toast.error(error.message || 'Could not switch profile')
    }
  }

  const handleCreateProfile = async event => {
    event.preventDefault()
    const name = newProfileName.trim()
    if (!name) return
    const id = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || `custom_${Date.now()}`
    try {
      await api.upsertBoosterProfile(id, {
        name,
        description: newProfileDesc.trim() || 'Custom app boost profile.',
        switch_power_plan: true,
        power_plan_mode: 'high_performance',
        app_rules: draftRules,
        set_active: true,
      })
      setNewProfileName('')
      setNewProfileDesc('')
      setShowNewProfile(false)
      toast.success(`Created profile "${name}"`)
      await loadAll(true, true)
    } catch (error) {
      toast.error(error.message || 'Could not create profile')
    }
  }

  const openProfileEditor = profile => {
    setEditor({
      id: profile.id,
      builtin: Boolean(profile.builtin),
      name: profile.name || '',
      description: profile.description || '',
      switch_power_plan: profile.switch_power_plan ?? true,
      power_plan_mode: profile.power_plan_mode || 'high_performance',
      app_rules: { ...(profile.app_rules || {}) },
    })
    setEditorExe('')
    setEditorAction('close')
  }

  const editorSetRule = (exe, action) =>
    setEditor(prev => ({ ...prev, app_rules: { ...prev.app_rules, [exe]: action } }))

  const editorRemoveRule = exe =>
    setEditor(prev => {
      const next = { ...prev.app_rules }
      delete next[exe]
      return { ...prev, app_rules: next }
    })

  const handleEditorAddRule = event => {
    event.preventDefault()
    const raw = editorExe.trim().toLowerCase()
    if (!raw) return
    const exe = raw.includes('.') ? raw : `${raw}.exe`
    editorSetRule(exe, editorAction)
    setEditorExe('')
  }

  const handleEditorSave = async () => {
    if (!editor || !editor.name.trim()) {
      toast.error('Give the profile a name')
      return
    }
    try {
      await api.upsertBoosterProfile(editor.id, {
        name: editor.name.trim(),
        description: editor.description.trim(),
        switch_power_plan: editor.switch_power_plan,
        power_plan_mode: editor.power_plan_mode,
        app_rules: editor.app_rules,
        set_active: editor.id === activeProfileId,
      })
      toast.success(`Saved ${editor.name.trim()}`)
      setEditor(null)
      await loadAll(true, true)
    } catch (error) {
      toast.error(error.message || 'Could not save profile')
    }
  }

  const handleEditorReset = async () => {
    if (!editor?.builtin) return
    try {
      const res = await api.resetBoosterProfile(editor.id)
      toast.success(res?.message || 'Profile reset to default')
      setEditor(null)
      await loadAll(true, true)
    } catch (error) {
      toast.error(error.message || 'Could not reset profile')
    }
  }

  const handleDeleteProfile = async profile => {
    try {
      await api.deleteBoosterProfile(profile.id)
      toast.success(`Deleted ${profile.name}`)
      await loadAll(true, true)
    } catch (error) {
      toast.error(error.message || 'Could not delete profile')
    }
  }

  const handleToggleAutoBoost = async () => {
    const current = status?.settings?.auto_boost_enabled ?? true
    await updateSetting({ auto_boost_enabled: !current }, !current ? 'Auto-Boost enabled' : 'Auto-Boost paused')
  }

  const updateSetting = async (patch, successToast = null) => {
    try {
      const res = await api.updateBoosterSettings(patch)
      setStatus(prev => ({ ...(prev || {}), settings: res.settings }))
      if (successToast) toast.success(successToast)
    } catch (error) {
      toast.error(error.message || 'Could not update setting')
    }
  }

  const handleToggleService = async svcName => {
    const current = new Set(status?.settings?.services_to_stop || [])
    if (current.has(svcName)) current.delete(svcName)
    else current.add(svcName)
    const nextList = Array.from(current)
    await updateSetting({ services_to_stop: nextList })
    setServices(prev => prev.map(s => (s.name === svcName ? { ...s, selected: current.has(s.name) } : s)))
  }

  const handleAddProtected = async event => {
    event.preventDefault()
    const raw = newProtectedExe.trim().toLowerCase()
    if (!raw) return
    const exe = raw.endsWith('.exe') ? raw : `${raw}.exe`
    if (protectedExtras.includes(exe)) {
      toast('Already protected')
      return
    }
    try {
      const res = await api.updateProtectedExtras([...protectedExtras, exe])
      setProtectedExtras(res.protected_extras || [])
      setNewProtectedExe('')
      toast.success(`Protected ${exe}`)
      await loadAll(true)
    } catch (error) {
      toast.error(error.message || 'Could not update protected list')
    }
  }

  const handleRemoveProtected = async exe => {
    try {
      const res = await api.updateProtectedExtras(protectedExtras.filter(x => x !== exe))
      setProtectedExtras(res.protected_extras || [])
      toast.success(`Removed ${exe} from protected list`)
      await loadAll(true)
    } catch (error) {
      toast.error(error.message || 'Could not update protected list')
    }
  }

  const handleScanGames = async () => {
    setScanning(true)
    try {
      const res = await api.scanInstalledGames()
      const found = res?.games || []
      setDiscoveredGames(found)
      if (found.length) toast.success(`Found ${found.length} Steam game${found.length === 1 ? '' : 's'}`)
      else toast('No Steam games found in default folders')
    } catch (error) {
      toast.error(error.message || 'Scan failed')
    } finally {
      setScanning(false)
    }
  }

  const saveGamesList = async nextGames => {
    try {
      const res = await api.saveWatchedGames(nextGames)
      setWatchedGames(res?.games || nextGames)
    } catch (error) {
      toast.error(error.message || 'Could not save watched games')
    }
  }

  const handleAddWatchedGame = async game => {
    const exe = (game.exe || '').trim().toLowerCase()
    if (!exe) return
    const normalizedExe = exe.endsWith('.exe') ? exe : `${exe}.exe`
    if (watchedGames.some(g => g.exe === normalizedExe)) {
      toast('Already watching this game')
      return
    }
    const next = [
      ...watchedGames,
      {
        exe: normalizedExe,
        name: (game.name || normalizedExe.replace('.exe', '')).trim(),
        profile_id: game.profile_id || activeProfileId || 'gaming',
        enabled: true,
        source: game.source || 'custom',
      },
    ]
    await saveGamesList(next)
    toast.success(`Watching ${game.name || normalizedExe}`)
  }

  const handleCustomGameSubmit = async event => {
    event.preventDefault()
    if (!customGameExe.trim()) return
    await handleAddWatchedGame({
      name: customGameName.trim() || customGameExe.replace(/\.exe$/i, ''),
      exe: customGameExe.trim(),
      source: 'custom',
    })
    setCustomGameName('')
    setCustomGameExe('')
  }

  const handleRemoveWatchedGame = async exe => {
    await saveGamesList(watchedGames.filter(g => g.exe !== exe))
    toast.success('Removed from Auto-Boost')
  }

  const handleToggleWatchedGame = async exe => {
    await saveGamesList(watchedGames.map(g => (g.exe === exe ? { ...g, enabled: !g.enabled } : g)))
  }

  return (
    <div className="booster-workspace">
      <div className="booster-shell">
        {/* Hero Stage */}
        <section className={`booster-hero ${isActive ? 'is-active' : ''} ${working ? 'is-boosting' : ''}`}>
          <div className="booster-gauge-wrap" aria-label={`Memory usage ${Math.round(mem.percent || 0)} percent`}>
            <div className="booster-gauge-orbit" aria-hidden="true" />
            <svg className="booster-gauge-svg" viewBox="0 0 112 112" aria-hidden="true">
              <circle className="booster-gauge-track" cx="56" cy="56" r={GAUGE_RADIUS} />
              <circle
                className="booster-gauge-fill"
                cx="56"
                cy="56"
                r={GAUGE_RADIUS}
                strokeDasharray={GAUGE_CIRCUMFERENCE}
                strokeDashoffset={gaugeOffset}
              />
            </svg>
            <div className="booster-gauge-center">
              <span className="booster-gauge-pct">{Math.round(mem.percent || 0)}%</span>
              <span className="booster-gauge-sub">RAM</span>
            </div>
          </div>

          <div className="booster-hero-info">
            <div className="booster-status-row">
              <span className={`booster-pill ${isActive ? 'live' : ''}`}>
                {isActive && <i className="booster-pulse-dot" aria-hidden="true" />}
                {isActive ? `ACTIVE · ${session?.profile_name || 'Boost'}` : `READY · ${activeProfile?.name || 'Gaming Boost'}`}
              </span>
              {isActive && (status?.summary?.ram_freed_mb || 0) >= 20 && (
                <span className="booster-pill freed">
                  <Sparkles size={11} />
                  {formatRam(status.summary.ram_freed_mb)} freed
                </span>
              )}
              <span className="booster-pill">
                <Gamepad2 size={11} />
                Auto-Boost {status?.settings?.auto_boost_enabled ? 'On' : 'Off'}
              </span>
              {status && !elevated && (
                <span
                  className="booster-pill"
                  title="Aiden isn't running as Administrator, so Clean memory can only trim background apps. Admin mode starts Aiden elevated with a single Windows prompt."
                >
                  <ShieldCheck size={11} />
                  Admin mode off
                  {isDesktopApp() && (
                    <button type="button" className="booster-wake-btn" onClick={handleEnableAdminMode} style={{ marginLeft: 6 }}>
                      Enable
                    </button>
                  )}
                </span>
              )}
            </div>

            <h1>{isActive ? 'PC is Boosted' : 'Game Booster & App Manager'}</h1>
            <p className="booster-hero-desc">
              {isActive
                ? `${managedApps.length} app${managedApps.length === 1 ? '' : 's'} changed${lastApply ? ` of ${lastApply.rule_count} in the profile` : ''}${notRunning.length ? `; ${notRunning.length} profile app${notRunning.length === 1 ? ' wasn\'t' : 's weren\'t'} running, so nothing was needed` : ''}${session?.active_power_plan ? ` · ${session.active_power_plan} power` : ''}. Restore everything in one click when you finish.`
                : 'Close or Super Sleep background apps before gaming, switch to High Performance power, and wake everything back up cleanly.'}
            </p>

            <div className="booster-metrics-strip">
              <span>Memory: <strong>{mem.used_gb} / {mem.total_gb} GB</strong> ({mem.available_gb} GB free)</span>
              <span>Selected: <strong>{selectedActionCounts.close} close · {selectedActionCounts.suspend} sleep · {selectedActionCounts.eco} eco</strong></span>
              {!isActive && estimatedReclaimMb > 0 && (
                <span>Est. reclaim: <strong>~{formatRam(estimatedReclaimMb)}</strong></span>
              )}
            </div>
          </div>

          <div className="booster-cta-col">
            {isActive ? (
              <>
                {hasPendingChanges && (
                  <button
                    className="booster-primary-btn"
                    onClick={handleBoost}
                    disabled={!connected || working}
                    title="Apply the profile and rule changes you made since the boost started"
                  >
                    <Zap size={17} className={working ? 'booster-spin' : ''} />
                    {working
                      ? 'Applying…'
                      : profileMismatch
                        ? `Apply ${activeProfile?.name || 'profile'}`
                        : `Apply changes (${pendingRuleKeys.length})`}
                  </button>
                )}
                <button
                  className="booster-primary-btn restore"
                  onClick={handleRestoreAll}
                  disabled={!connected || working}
                >
                  <RotateCcw size={17} className={working ? 'booster-spin' : ''} />
                  {working && !hasPendingChanges ? 'Restoring…' : 'Restore All Apps'}
                </button>
              </>
            ) : (
              <button
                className="booster-primary-btn"
                onClick={handleBoost}
                disabled={!connected || working}
              >
                <Zap size={17} className={working ? 'booster-spin' : ''} />
                {working ? 'Boosting…' : 'Boost PC Now'}
              </button>
            )}
            <button
              className="booster-secondary-btn"
              onClick={handleCleanMemory}
              disabled={!connected || cleaning}
              title="Clears Windows' cached memory and trims background apps (never the game you're in). Most of it is cache, so apps may reload pages. System-wide steps need Admin mode."
            >
              <Sparkles size={13} className={cleaning ? 'booster-spin' : ''} />
              {cleaning ? 'Cleaning…' : 'Clean memory'}
            </button>
            <button
              className="booster-secondary-btn"
              onClick={() => loadAll(true)}
              disabled={!connected || loading}
            >
              <RefreshCw size={13} className={loading ? 'booster-spin' : ''} />
              Refresh apps
            </button>
            {status?.last_clean && (
              <small className="booster-clean-note">Last clean: {status.last_clean.message}</small>
            )}
          </div>
        </section>

        {isActive && lastApply && subTab === 'apps' && (
          <BoostSummary
            lastApply={lastApply}
            summary={status?.last_boost_summary}
            changedCount={changedCount}
            notRunning={notRunning}
            hasPendingChanges={hasPendingChanges}
            profileMismatch={profileMismatch}
            activeProfileName={activeProfile?.name}
            pendingCount={pendingRuleKeys.length}
          />
        )}

        {/* Sub-navigation */}
        <div className="booster-subnav">
          <div className="booster-tabs" role="tablist" aria-label="Game Booster sections">
            <button
              role="tab"
              aria-selected={subTab === 'apps'}
              className={subTab === 'apps' ? 'active' : ''}
              onClick={() => setSubTab('apps')}
            >
              <Cpu size={14} />
              Running Apps
              <span className="booster-tab-badge">{apps.length}</span>
            </button>
            <button
              role="tab"
              aria-selected={subTab === 'profiles'}
              className={subTab === 'profiles' ? 'active' : ''}
              onClick={() => setSubTab('profiles')}
            >
              <Layers size={14} />
              Profiles
              <span className="booster-tab-badge">{profiles.length}</span>
            </button>
            <button
              role="tab"
              aria-selected={subTab === 'games'}
              className={subTab === 'games' ? 'active' : ''}
              onClick={() => setSubTab('games')}
            >
              <Gamepad2 size={14} />
              Auto-Boost Games
              <span className="booster-tab-badge">{watchedGames.length}</span>
            </button>
            <button
              role="tab"
              aria-selected={subTab === 'settings'}
              className={subTab === 'settings' ? 'active' : ''}
              onClick={() => setSubTab('settings')}
            >
              <SlidersHorizontal size={14} />
              Advanced Settings
            </button>
          </div>

          {subTab === 'apps' && (
            <button className="booster-secondary-btn" onClick={handleSaveRulesToProfile} disabled={!connected}>
              <Save size={13} />
              Save rules to {activeProfile?.name || 'profile'}
            </button>
          )}
        </div>

        {/* Active Managed Apps Tray */}
        {pendingApps.length > 0 && subTab === 'apps' && (
          <section className="booster-managed-tray is-warning" aria-label="Apps that could not be restored">
            <div className="booster-section-head">
              <h2>
                <AlertTriangle size={15} />
                Couldn't restore {pendingApps.length} item{pendingApps.length === 1 ? '' : 's'}
              </h2>
              {pendingApps.some(a => a.needs_admin) && (
                <button className="booster-secondary-btn" onClick={() => handleRetryAdmin(null)} disabled={!connected || Boolean(wakingKey)}>
                  <ShieldCheck size={13} className={wakingKey === '__admin__' ? 'booster-spin' : ''} />
                  {adminLabel} for all
                </button>
              )}
            </div>
            <div className="booster-managed-grid">
              {pendingApps.map(app => (
                <PendingChip
                  key={app.key}
                  app={app}
                  busy={busyKey(app.key)}
                  adminLabel={adminLabel}
                  onRetry={() => handleWakeSingle(app.key)}
                  onAdmin={() => handleRetryAdmin([app.key])}
                  onDismiss={() => handleDismiss([app.key])}
                />
              ))}
            </div>
          </section>
        )}

        {(managedApps.length > 0 || skippedApps.length > 0) && subTab === 'apps' && (
          <section className="booster-managed-tray" aria-label="Managed apps">
            {managedApps.length > 0 && (
              <>
                <div className="booster-section-head">
                  <h2>
                    <Moon size={15} />
                    Sleeping & Closed Apps ({managedApps.length})
                  </h2>
                  <small>Wake a single app anytime or restore everything at once</small>
                </div>
                <div className="booster-managed-grid">
                  {managedApps.map(app => (
                    app.restore_error ? (
                      <PendingChip
                        key={app.key}
                        app={app}
                        busy={busyKey(app.key)}
                        adminLabel={adminLabel}
                        onRetry={() => handleWakeSingle(app.key)}
                        onAdmin={() => handleRetryAdmin([app.key])}
                        onDismiss={() => handleDismiss([app.key])}
                      />
                    ) : (
                      <div key={app.key} className="booster-managed-chip">
                        <div style={{ minWidth: 0 }}>
                          <strong>{app.display_name}</strong>
                          <span>
                            {app.action === 'suspended' ? 'Super Sleep · 0% CPU' : app.action === 'eco' ? 'Eco Mode' : 'Closed'}
                            {app.memory_mb ? ` · ${formatRam(app.memory_mb)}` : ''}
                          </span>
                        </div>
                        <button
                          className="booster-wake-btn"
                          onClick={() => handleWakeSingle(app.key)}
                          disabled={busyKey(app.key)}
                        >
                          <RotateCcw size={12} className={wakingKey === app.key ? 'booster-spin' : ''} />
                          {app.action === 'suspended' ? 'Wake' : app.action === 'eco' ? 'Normal' : 'Relaunch'}
                        </button>
                      </div>
                    )
                  ))}
                </div>
              </>
            )}
            {skippedApps.length > 0 && (
              <div style={managedApps.length > 0 ? { marginTop: 14, paddingTop: 12, borderTop: '1px solid rgba(219, 121, 105, 0.25)' } : undefined}>
                <div className="booster-skipped-head">
                  <span>
                    <AlertTriangle size={13} />
                    <strong>Couldn't change {skippedApps.length} app{skippedApps.length === 1 ? '' : 's'}</strong>
                  </span>
                  {skippedApps.some(s => s.needs_admin) && (
                    <button className="booster-wake-btn" onClick={() => handleRetryAdmin(null)} disabled={!connected || Boolean(wakingKey)}>
                      <ShieldCheck size={12} className={wakingKey === '__admin__' ? 'booster-spin' : ''} />
                      {adminLabel}
                    </button>
                  )}
                </div>
                <div className="booster-chip-list">
                  {skippedApps.map(item => (
                    <span key={item.key} className="booster-risk-badge" title={item.reason}>
                      {item.display_name} · {item.reason}
                      <button
                        type="button"
                        className="booster-chip-x"
                        aria-label={`Dismiss ${item.display_name}`}
                        onClick={() => handleDismiss([item.key])}
                      >
                        <X size={11} />
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>
        )}

        {/* TAB 1: RUNNING APPS */}
        {subTab === 'apps' && (
          <section className="booster-card">
            <div className="booster-toolbar">
              <div className="booster-search">
                <Search size={14} />
                <input
                  type="text"
                  placeholder="Filter running apps (Chrome, VS Code, Discord…)"
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                />
              </div>
              {isActive && (
                <button className="booster-secondary-btn" onClick={handleBoost} disabled={!connected || working}>
                  <Zap size={13} />
                  Apply new selections
                </button>
              )}
            </div>

            {loading ? (
              <p className="booster-hero-desc">Scanning running processes…</p>
            ) : filteredApps.length === 0 ? (
              <p className="booster-hero-desc">No matching running apps found.</p>
            ) : (
              <div className="booster-app-list">
                {filteredApps.map(app => {
                  const chosen = draftRules[app.key] || 'keep'
                  const pct = Math.min(100, Math.max(4, Math.round((app.memory_mb / maxAppRam) * 100)))
                  return (
                    <div key={app.key} className={`booster-app-row action-${chosen}`}>
                      <div className="booster-app-name">
                        <strong>
                          {app.display_name}
                          {app.suspended && <span className="booster-pill live">Sleeping</span>}
                          {app.requires_admin && (
                            <span className="booster-risk-badge" title="This app runs elevated or as a Windows service. If boosting can't touch it, use Retry as admin — Windows asks once, no Aiden restart needed.">
                              <AlertTriangle size={10} />
                              Needs Admin
                            </span>
                          )}
                          {app.suspend_risk && chosen === 'suspend' && (
                            <span className="booster-risk-badge" title="Network/audio apps can drop voice or streams when frozen. Eco mode is safer.">
                              <AlertTriangle size={10} />
                              Eco safer
                            </span>
                          )}
                        </strong>
                        <small>
                          {app.key} · {app.pid_count} {app.pid_count === 1 ? 'process' : 'processes'} · {app.category}
                        </small>
                      </div>

                      <div className="booster-ram-cell">
                        <div className="booster-ram-label">
                          <span>{formatRam(app.memory_mb)}</span>
                          <span>{app.cpu_percent > 0 ? `${app.cpu_percent.toFixed(1)}% CPU` : 'Idle'}</span>
                        </div>
                        <div className="booster-ram-bar">
                          <div className="booster-ram-bar-fill" style={{ width: `${pct}%` }} />
                        </div>
                      </div>

                      <div className="booster-mode-group" role="group" aria-label={`Action for ${app.display_name}`}>
                        {(['keep', 'eco', 'suspend', 'close']).map(modeKey => {
                          const Icon = ACTION_META[modeKey].icon
                          const active = chosen === modeKey
                          return (
                            <button
                              key={modeKey}
                              type="button"
                              className={active ? `active-${modeKey}` : ''}
                              onClick={() => setAppAction(app.key, modeKey)}
                              title={
                                modeKey === 'suspend'
                                  ? 'Super Sleep: freeze threads (0% CPU) and trim RAM to pagefile'
                                  : modeKey === 'close'
                                    ? 'Close gracefully and relaunch on Restore'
                                    : modeKey === 'eco'
                                      ? 'Windows Efficiency Mode (low CPU priority)'
                                      : 'Leave untouched'
                              }
                            >
                              <Icon size={12} />
                              {ACTION_META[modeKey].label}
                            </button>
                          )
                        })}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        )}

        {/* TAB 2: PROFILES */}
        {subTab === 'profiles' && (
          <section className="booster-card">
            <div className="booster-section-head">
              <h2><Layers size={15} /> Boost Profiles</h2>
              <button className="booster-secondary-btn" onClick={() => setShowNewProfile(v => !v)}>
                <Plus size={13} />
                New profile
              </button>
            </div>

            {showNewProfile && (
              <form className="booster-inline-form" onSubmit={handleCreateProfile}>
                <input
                  type="text"
                  placeholder="Profile name (e.g. Valorant)"
                  value={newProfileName}
                  onChange={e => setNewProfileName(e.target.value)}
                  required
                />
                <input
                  type="text"
                  placeholder="Short description"
                  value={newProfileDesc}
                  onChange={e => setNewProfileDesc(e.target.value)}
                  style={{ flex: 1, minWidth: 200 }}
                />
                <button type="submit" className="booster-secondary-btn">
                  <Check size={13} />
                  Create from current selections
                </button>
              </form>
            )}

            <div className="booster-profiles-grid">
              {profiles.map(profile => {
                const rules = Object.values(profile.app_rules || {})
                const closeC = rules.filter(r => r === 'close').length
                const sleepC = rules.filter(r => r === 'suspend').length
                const ecoC = rules.filter(r => r === 'eco').length
                const selected = profile.id === activeProfileId
                return (
                  <div key={profile.id} className={`booster-profile-card ${selected ? 'selected' : ''}`}>
                    <div className="booster-mini-top">
                      <h3>{profile.name}</h3>
                      {selected && <span className="booster-pill live">Selected</span>}
                    </div>
                    <p>{profile.description || 'Custom boost profile.'}</p>
                    <div className="booster-rule-tags">
                      {closeC > 0 && <span className="booster-rule-tag">{closeC} Close</span>}
                      {sleepC > 0 && <span className="booster-rule-tag">{sleepC} Super Sleep</span>}
                      {ecoC > 0 && <span className="booster-rule-tag">{ecoC} Eco</span>}
                      {profile.switch_power_plan && <span className="booster-rule-tag">High Perf Power</span>}
                    </div>
                    <div className="booster-mini-actions">
                      <button
                        className="booster-secondary-btn"
                        onClick={() => handleSelectProfile(profile)}
                        disabled={selected}
                      >
                        {selected ? 'Active Profile' : 'Use Profile'}
                      </button>
                      <button
                        className="booster-secondary-btn"
                        onClick={() => openProfileEditor(profile)}
                        aria-label={`Edit ${profile.name}`}
                        style={{ flex: '0 0 auto' }}
                      >
                        <Pencil size={13} />
                        Edit
                      </button>
                      {!profile.builtin && (
                        <button
                          className="booster-secondary-btn"
                          onClick={() => handleDeleteProfile(profile)}
                          aria-label={`Delete ${profile.name}`}
                          style={{ flex: '0 0 auto' }}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </section>
        )}

        {/* TAB 3: AUTO-BOOST GAMES */}
        {subTab === 'games' && (
          <section className="booster-card">
            <div className="booster-section-head">
              <div>
                <h2><Gamepad2 size={15} /> Auto-Boost Watcher</h2>
                <small>Automatically boosts when a watched game launches and restores 10s after it exits</small>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="booster-secondary-btn" onClick={handleToggleAutoBoost} disabled={!connected}>
                  <Zap size={13} />
                  Auto-Boost: {status?.settings?.auto_boost_enabled ? 'ON' : 'OFF'}
                </button>
                <button className="booster-secondary-btn" onClick={handleScanGames} disabled={!connected || scanning}>
                  <Radar size={13} className={scanning ? 'booster-spin' : ''} />
                  {scanning ? 'Scanning Steam…' : 'Scan Steam Games'}
                </button>
              </div>
            </div>

            <form className="booster-inline-form" onSubmit={handleCustomGameSubmit}>
              <input
                type="text"
                placeholder="Game name (e.g. Cyberpunk 2077)"
                value={customGameName}
                onChange={e => setCustomGameName(e.target.value)}
              />
              <input
                type="text"
                placeholder="Executable (e.g. Cyberpunk2077.exe)"
                value={customGameExe}
                onChange={e => setCustomGameExe(e.target.value)}
                required
                style={{ flex: 1, minWidth: 200 }}
              />
              <button type="submit" className="booster-secondary-btn">
                <Plus size={13} />
                Add game
              </button>
            </form>

            {watchedGames.length === 0 ? (
              <p className="booster-hero-desc">
                No games watched yet. Click <strong>Scan Steam Games</strong> or add any game executable above.
              </p>
            ) : (
              <div className="booster-games-grid">
                {watchedGames.map(game => (
                  <div key={game.exe} className="booster-game-item">
                    <div style={{ minWidth: 0 }}>
                      <strong>{game.name}</strong>
                      <small>{game.exe} · {game.profile_id}</small>
                    </div>
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button
                        className="booster-secondary-btn"
                        onClick={() => handleToggleWatchedGame(game.exe)}
                      >
                        {game.enabled ? 'On' : 'Off'}
                      </button>
                      <button
                        className="booster-secondary-btn"
                        onClick={() => handleRemoveWatchedGame(game.exe)}
                        aria-label={`Remove ${game.name}`}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {discoveredGames.length > 0 && (
              <div style={{ marginTop: 22 }}>
                <div className="booster-section-head">
                  <h2><Sparkles size={14} /> Discovered Steam Games ({discoveredGames.length})</h2>
                  <small>Click Add to enable Auto-Boost</small>
                </div>
                <div className="booster-games-grid">
                  {discoveredGames.map(game => {
                    const already = watchedGames.some(w => w.exe === game.exe)
                    return (
                      <div key={game.exe} className="booster-game-item">
                        <div style={{ minWidth: 0 }}>
                          <strong>{game.name}</strong>
                          <small>{game.exe}</small>
                        </div>
                        <button
                          className="booster-secondary-btn"
                          onClick={() => handleAddWatchedGame(game)}
                          disabled={already}
                        >
                          {already ? <><Check size={12} /> Added</> : <><Plus size={12} /> Add</>}
                        </button>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}
          </section>
        )}

        {/* TAB 4: ADVANCED SETTINGS */}
        {subTab === 'settings' && (
          <section className="booster-card">
            <div className="booster-section-head">
              <div>
                <h2><SlidersHorizontal size={15} /> Advanced Boost & Safety Controls</h2>
                <small>Fine-tune exactly what gets boosted, protected, or skipped — smarter and safer than Razer Cortex</small>
              </div>
              {status?.on_battery && (
                <span className="booster-pill live">
                  <BatteryCharging size={12} />
                  Running on Battery
                </span>
              )}
            </div>

            <div className="booster-settings-grid">
              {/* Memory clean (Mem Reduct style) */}
              <div className="booster-setting-group">
                <h3><Sparkles size={14} /> Memory Clean</h3>
                <small className="booster-hero-desc" style={{ display: 'block', marginBottom: 8 }}>
                  Frees Windows' cached memory like Mem Reduct, in this order. Most of it is cache that Windows refills as needed, so apps may
                  reload pages afterwards and apps on HDD drives can stutter briefly. The foreground game, Aiden and protected apps are never trimmed.
                  The system-wide steps need Admin mode.
                </small>
                {MEMORY_CLEAN_TOGGLES.map(({ key, title, desc }) => {
                  const on = Boolean(status?.settings?.[key] ?? true)
                  return (
                    <div className="booster-toggle-row" key={key}>
                      <div>
                        <strong>{title}</strong>
                        <small>{desc}</small>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-label={title}
                        aria-checked={on}
                        className={`booster-switch ${on ? 'on' : ''}`}
                        onClick={() => updateSetting({ [key]: !on })}
                      />
                    </div>
                  )
                })}
                <div className="booster-toggle-row">
                  <div>
                    <strong>Auto clean above</strong>
                    <small>Clean when RAM use crosses this level (at most every 10 minutes, only in Admin mode).</small>
                  </div>
                  <select
                    className="booster-select-input"
                    aria-label="Auto clean threshold"
                    value={String(status?.settings?.auto_clean_threshold_percent || 0)}
                    onChange={e => updateSetting({ auto_clean_threshold_percent: Number(e.target.value) }, 'Auto clean updated')}
                  >
                    <option value="0">Off</option>
                    <option value="80">80%</option>
                    <option value="85">85%</option>
                    <option value="90">90%</option>
                    <option value="95">95%</option>
                  </select>
                </div>
              </div>

              {/* Power & Performance */}
              <div className="booster-setting-group">
                <h3><Zap size={14} /> Power & CPU Tuning</h3>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Switch Windows Power Plan</strong>
                    <small>Automatically activate High/Ultimate Performance during boost and revert to your previous plan on restore.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.switch_power_plan)}
                    className={`booster-switch ${status?.settings?.switch_power_plan ? 'on' : ''}`}
                    onClick={() => updateSetting({ switch_power_plan: !status?.settings?.switch_power_plan })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Target Power Plan</strong>
                    <small>Ultimate Performance falls back to High Performance if unavailable.</small>
                  </div>
                  <select
                    className="booster-select-input"
                    value={status?.settings?.power_plan_mode || 'high_performance'}
                    onChange={e => updateSetting({ power_plan_mode: e.target.value }, 'Power plan target updated')}
                  >
                    <option value="high_performance">High Performance</option>
                    <option value="ultimate_performance">Ultimate Performance</option>
                    <option value="balanced">Balanced</option>
                  </select>
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Battery / Laptop Guard</strong>
                    <small>Skip switching to High Performance when unplugged on battery so thermals and battery life stay safe.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.only_switch_power_on_ac)}
                    className={`booster-switch ${status?.settings?.only_switch_power_on_ac ? 'on' : ''}`}
                    onClick={() => updateSetting({ only_switch_power_on_ac: !status?.settings?.only_switch_power_on_ac })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Boost Game CPU Priority</strong>
                    <small>Set auto-detected games to High Priority. Leave off on Intel 12th–15th Gen / AMD X3D if Windows Thread Director prefers Normal.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.boost_game_priority)}
                    className={`booster-switch ${status?.settings?.boost_game_priority ? 'on' : ''}`}
                    onClick={() => updateSetting({ boost_game_priority: !status?.settings?.boost_game_priority })}
                  />
                </div>
              </div>

              {/* Close, Super Sleep & Restore Safety */}
              <div className="booster-setting-group">
                <h3><Shield size={14} /> Close, Super Sleep & Restore Safety</h3>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Trim RAM on Super Sleep</strong>
                    <small>Flush frozen app memory pages to pagefile via EmptyWorkingSet. Only touches sleeping apps — avoids Standby RAM micro-stutters.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.trim_ram_on_suspend)}
                    className={`booster-switch ${status?.settings?.trim_ram_on_suspend ? 'on' : ''}`}
                    onClick={() => updateSetting({ trim_ram_on_suspend: !status?.settings?.trim_ram_on_suspend })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Force-Kill Unresponsive Apps</strong>
                    <small>Turn OFF to keep apps alive if they show an unsaved-changes prompt after graceful WM_CLOSE times out.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.force_kill_unresponsive)}
                    className={`booster-switch ${status?.settings?.force_kill_unresponsive ? 'on' : ''}`}
                    onClick={() => updateSetting({ force_kill_unresponsive: !status?.settings?.force_kill_unresponsive })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Graceful Close Wait (sec)</strong>
                    <small>Seconds to wait for apps to save session state cleanly before terminating.</small>
                  </div>
                  <input
                    type="number"
                    min="1"
                    max="10"
                    step="0.5"
                    className="booster-number-input"
                    value={status?.settings?.graceful_close_timeout_seconds ?? 2.5}
                    onChange={e => updateSetting({ graceful_close_timeout_seconds: Number(e.target.value) })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Restore Relaunch Stagger (ms)</strong>
                    <small>Delay between relaunching closed apps so your CPU & SSD don't spike all at once.</small>
                  </div>
                  <input
                    type="number"
                    min="0"
                    max="2000"
                    step="50"
                    className="booster-number-input"
                    value={status?.settings?.relaunch_delay_ms ?? 250}
                    onChange={e => updateSetting({ relaunch_delay_ms: Number(e.target.value) })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Auto-Restore on Game Exit</strong>
                    <small>Automatically wake sleeping apps & relaunch closed apps after the exit grace period.</small>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.auto_restore_on_exit ?? true)}
                    className={`booster-switch ${status?.settings?.auto_restore_on_exit !== false ? 'on' : ''}`}
                    onClick={() => updateSetting({ auto_restore_on_exit: !(status?.settings?.auto_restore_on_exit ?? true) })}
                  />
                </div>

                <div className="booster-toggle-row">
                  <div>
                    <strong>Exit Grace Period (sec)</strong>
                    <small>Wait before restoring after a game closes (prevents thrashing during anti-cheat or launcher handoffs).</small>
                  </div>
                  <input
                    type="number"
                    min="3"
                    max="60"
                    step="1"
                    className="booster-number-input"
                    value={status?.settings?.exit_grace_seconds ?? 10}
                    onChange={e => updateSetting({ exit_grace_seconds: Number(e.target.value) })}
                  />
                </div>
              </div>
            </div>

            {/* Windows Services */}
            <div className="booster-setting-group" style={{ marginTop: 16 }}>
              <div className="booster-section-head" style={{ marginBottom: 4 }}>
                <h3><Server size={14} /> Background Windows Services (Optional)</h3>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <small style={{ color: 'var(--quiet)', fontSize: 10 }}>
                    {status?.settings?.stop_services_enabled ? 'Enabled (restarts on restore)' : 'Disabled'}
                  </small>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(status?.settings?.stop_services_enabled)}
                    className={`booster-switch ${status?.settings?.stop_services_enabled ? 'on' : ''}`}
                    onClick={() => updateSetting({ stop_services_enabled: !status?.settings?.stop_services_enabled })}
                  />
                </div>
              </div>
              <p className="booster-hero-desc" style={{ marginBottom: 6 }}>
                Only stops services that were already running and restarts those exact ones on Restore. Xbox Live, Audio, Networking & Defender are never touched. (Stopping services needs Administrator rights; if a service can't be restarted on Restore, use Retry as admin.)
              </p>
              <div className="booster-games-grid">
                {services.map(svc => (
                  <div key={svc.name} className="booster-service-row">
                    <div style={{ minWidth: 0 }}>
                      <strong>
                        {svc.label}
                        <span className={`booster-pill ${svc.status === 'running' ? 'live' : ''}`}>
                          {svc.status}
                        </span>
                      </strong>
                      <small>{svc.description}</small>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={Boolean(svc.selected)}
                      className={`booster-switch ${svc.selected ? 'on' : ''}`}
                      onClick={() => handleToggleService(svc.name)}
                    />
                  </div>
                ))}
              </div>
            </div>

            {/* Protected Never-Touch Exclusions */}
            <div className="booster-setting-group" style={{ marginTop: 16 }}>
              <h3><Shield size={14} /> Protected / Never-Touch Exclusions</h3>
              <p className="booster-hero-desc">
                Apps listed here can never be closed or suspended by any profile. Core Windows, Defender, Explorer, GPU fan curves (Afterburner / FanControl), and Aiden itself are protected automatically.
              </p>
              <form className="booster-inline-form" onSubmit={handleAddProtected} style={{ marginBottom: 6 }}>
                <input
                  type="text"
                  placeholder="Add executable to protect (e.g. icue.exe)"
                  value={newProtectedExe}
                  onChange={e => setNewProtectedExe(e.target.value)}
                  style={{ flex: 1, minWidth: 200 }}
                />
                <button type="submit" className="booster-secondary-btn">
                  <Plus size={13} />
                  Protect app
                </button>
              </form>
              <div className="booster-chip-list">
                {protectedExtras.map(exe => (
                  <span key={exe} className="booster-chip">
                    <Shield size={11} style={{ color: 'var(--amber)' }} />
                    {exe}
                    <button
                      type="button"
                      aria-label={`Remove ${exe}`}
                      onClick={() => handleRemoveProtected(exe)}
                    >
                      <X size={12} />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          </section>
        )}
      </div>

      {editor && (
        <ProfileEditor
          editor={editor}
          setEditor={setEditor}
          apps={apps}
          exe={editorExe}
          setExe={setEditorExe}
          action={editorAction}
          setAction={setEditorAction}
          onSetRule={editorSetRule}
          onRemoveRule={editorRemoveRule}
          onAddRule={handleEditorAddRule}
          onSave={handleEditorSave}
          onReset={handleEditorReset}
          onClose={() => setEditor(null)}
        />
      )}
    </div>
  )
}
