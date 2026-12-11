import React, { useCallback, useEffect, useState } from 'react'
import {
  Download,
  FileText,
  FolderOpen,
  Power,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { toast } from 'react-hot-toast'

import { Button } from '../ui/button'
import { Label } from '../ui/label'
import { Switch } from '../ui/switch'
import { Badge } from '../ui/badge'
import { Separator } from '../ui/separator'
import api from '../../lib/api'
import {
  DEFAULT_DESKTOP_SETTINGS,
  desktopActions,
  isDesktopApp,
} from '../../lib/desktop'

const AppToggleRow = ({ id, label, hint, checked, onCheckedChange, disabled = false, badge }) => (
  <div className="setting-row border-b border-white/5 pb-4">
    <div className="flex items-start justify-between gap-6">
      <div className="max-w-lg">
        <div className="flex items-center gap-2">
          <Label htmlFor={id} className="text-sm font-medium text-white cursor-pointer">
            {label}
          </Label>
          {badge}
        </div>
        {hint && <p className="mt-1 text-xs text-white/50 leading-relaxed">{hint}</p>}
      </div>
      <div className="pt-0.5 shrink-0">
        <Switch
          id={id}
          aria-label={label}
          checked={Boolean(checked)}
          onCheckedChange={onCheckedChange}
          disabled={disabled}
        />
      </div>
    </div>
  </div>
)

const ApplicationSettingsPanel = ({ onDesktopSettingsChange }) => {
  const desktop = isDesktopApp()
  const [appSettings, setAppSettings] = useState(DEFAULT_DESKTOP_SETTINGS)
  const [desktopInfo, setDesktopInfo] = useState(null)
  const [setupStatus, setSetupStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [savingKey, setSavingKey] = useState('')
  const [restarting, setRestarting] = useState(false)

  const toggleAdminMode = async (enable) => {
    setSavingKey('admin_mode')
    try {
      if (enable) await desktopActions.enableAdminMode()
      else await desktopActions.disableAdminMode()
      toast.success(enable ? 'Admin mode enabled. Restart Aiden to run it elevated.' : 'Admin mode turned off.')
      setDesktopInfo(await desktopActions.getInfo().catch(() => null))
    } catch (error) {
      toast.error(typeof error === 'string' ? error : error?.message || 'Could not change Admin mode')
    } finally {
      setSavingKey('')
    }
  }

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [nativeSettings, info, backendSettings, setup] = await Promise.all([
        desktop ? desktopActions.getSettings().catch(() => null) : Promise.resolve(null),
        desktop ? desktopActions.getInfo().catch(() => null) : Promise.resolve(null),
        api.getDesktopSettings?.().catch(() => null),
        api.getSetupStatus?.().catch(() => null),
      ])
      const resolved = {
        ...DEFAULT_DESKTOP_SETTINGS,
        ...(backendSettings?.settings || {}),
        ...(nativeSettings || {}),
      }
      setAppSettings(resolved)
      if (info) setDesktopInfo(info)
      if (setup) setSetupStatus(setup)
    } finally {
      setLoading(false)
    }
  }, [desktop])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  useEffect(() => {
    const status = setupStatus?.vosk_download?.status
    if (status !== 'downloading' && status !== 'extracting') return undefined
    const timer = setInterval(async () => {
      try {
        const next = await api.getSetupStatus()
        setSetupStatus(next)
        if (next?.vosk_download?.status === 'done') {
          toast.success('Offline Vosk wake-word model installed')
        } else if (next?.vosk_download?.status === 'error') {
          toast.error(next.vosk_download.error || 'Vosk download failed')
        }
      } catch {
        // retry next tick
      }
    }, 1000)
    return () => clearInterval(timer)
  }, [setupStatus?.vosk_download?.status])

  const toggleSetting = async (key, value) => {
    const previous = appSettings
    const next = { ...appSettings, [key]: value }
    setAppSettings(next)
    setSavingKey(key)
    try {
      if (desktop) {
        await desktopActions.saveSettings({ [key]: value })
        // Best-effort sync to backend (non-fatal if engine is restarting).
        if (api.updateDesktopSettings) {
          await api.updateDesktopSettings({ [key]: value }).catch(() => {})
        }
      } else if (api.updateDesktopSettings) {
        await api.updateDesktopSettings({ [key]: value })
      }
      onDesktopSettingsChange?.(next)
      toast.success('Application setting updated')
    } catch (error) {
      setAppSettings(previous)
      toast.error(error?.message || 'Could not save application setting')
    } finally {
      setSavingKey('')
    }
  }

  const handleDownloadVosk = async () => {
    try {
      const result = await api.downloadVoskModel()
      setSetupStatus((prev) => ({
        ...(prev || {}),
        vosk_download: { status: result.status || 'downloading', progress: result.progress || 1 },
      }))
      toast.success('Downloading offline Vosk model…')
    } catch (error) {
      toast.error(error?.message || 'Could not start Vosk download')
    }
  }

  const handleRestartEngine = async () => {
    setRestarting(true)
    try {
      await desktopActions.restartBackend()
      toast.success('Restarting Aiden engine…')
    } catch (error) {
      toast.error(error?.message || 'Could not restart engine')
    } finally {
      setTimeout(() => setRestarting(false), 1800)
    }
  }

  const voskDownload = setupStatus?.vosk_download || { status: 'idle', progress: 0 }
  const voskDownloading = voskDownload.status === 'downloading' || voskDownload.status === 'extracting'

  if (loading) {
    return <div className="flex h-48 items-center justify-center text-white/55">Loading application settings…</div>
  }

  return (
    <section className="space-y-8 pb-20">
      <div>
        <p className="section-kicker">APPLICATION</p>
        <h2 className="mt-3 font-['Sora'] text-2xl font-medium tracking-tight text-white">
          Desktop behavior & startup
        </h2>
        <p className="mt-2 text-xs text-white/55 leading-relaxed max-w-2xl">
          Control how Aiden launches, greets you on startup, minimizes to the Windows system tray, and manages local app data.
        </p>
      </div>

      <div className="space-y-4">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-primary">
          <Sparkles className="h-3.5 w-3.5" />
          Startup & System Tray
        </div>

        <AppToggleRow
          id="app-minimize-startup"
          label="Minimize to tray on startup"
          hint="Shows the centered transparent splash screen while Aiden greets you on launch, then minimizes directly to the system tray without opening the main window."
          checked={appSettings.minimize_to_tray_on_startup}
          onCheckedChange={(v) => void toggleSetting('minimize_to_tray_on_startup', v)}
          disabled={savingKey === 'minimize_to_tray_on_startup'}
        />

        <AppToggleRow
          id="app-minimize-close"
          label="Minimize to tray on close"
          hint="Clicking the close (×) button hides Aiden to the Windows system tray so voice wake word, hotkeys, and Game Booster stay active."
          checked={appSettings.minimize_to_tray_on_close}
          onCheckedChange={(v) => void toggleSetting('minimize_to_tray_on_close', v)}
          disabled={savingKey === 'minimize_to_tray_on_close'}
        />

        <AppToggleRow
          id="app-show-splash"
          label="Show floating splash screen on launch"
          hint="Display the centered translucent splash wave synchronized with Aiden's spoken startup greeting."
          checked={appSettings.show_splash_screen}
          onCheckedChange={(v) => void toggleSetting('show_splash_screen', v)}
          disabled={savingKey === 'show_splash_screen'}
        />

        <AppToggleRow
          id="app-show-overlay"
          label="Show floating voice overlay when listening & speaking"
          hint="Display the click-through screen aura and floating voice capsule with live word-by-word captions whenever Aiden listens or speaks."
          checked={appSettings.show_voice_overlay}
          onCheckedChange={(v) => void toggleSetting('show_voice_overlay', v)}
          disabled={savingKey === 'show_voice_overlay'}
        />

        <AppToggleRow
          id="app-show-startup-animation"
          label="Play the startup light animation"
          hint="Once per launch, dim the desktop briefly and sweep a soft glow around the screen edge with the Aiden mark when Aiden comes online. Needs the floating voice overlay."
          checked={appSettings.show_startup_animation}
          onCheckedChange={(v) => void toggleSetting('show_startup_animation', v)}
          disabled={savingKey === 'show_startup_animation' || !appSettings.show_voice_overlay}
        />

        <AppToggleRow
          id="app-start-sound"
          label="Play startup chime before greeting"
          hint="Play the soft acoustic startup cue before Aiden speaks the greeting."
          checked={appSettings.start_sound_enabled}
          onCheckedChange={(v) => void toggleSetting('start_sound_enabled', v)}
          disabled={savingKey === 'start_sound_enabled'}
        />

        <AppToggleRow
          id="app-launch-startup"
          label="Launch Aiden when Windows starts"
          hint={
            desktopInfo?.startup_task_installed
              ? 'Starts Aiden elevated at sign-in through the Admin mode scheduled task (no Windows prompt).'
              : 'Automatically start Aiden in the background when you sign in to Windows.'
          }
          checked={appSettings.launch_at_startup}
          onCheckedChange={(v) => void toggleSetting('launch_at_startup', v)}
          disabled={savingKey === 'launch_at_startup'}
          badge={
            desktopInfo?.startup_task_installed ? (
              <Badge className="border-primary/25 bg-primary/10 text-primary text-[10px]">
                Admin mode
              </Badge>
            ) : null
          }
        />

        {desktop && (
          <AppToggleRow
            id="app-admin-mode"
            label="Admin mode"
            hint="Runs Aiden as Administrator so Game Booster can clean system memory. Windows asks once when you turn it on or off; apps Aiden opens still run as you."
            checked={Boolean(desktopInfo?.admin_mode_installed)}
            onCheckedChange={(v) => void toggleAdminMode(v)}
            disabled={savingKey === 'admin_mode'}
          />
        )}
      </div>

      <div className="space-y-4">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-primary">
          Window & Interface
        </div>

        <AppToggleRow
          id="app-always-on-top"
          label="Keep window always on top"
          hint="Pin Aiden above other desktop windows while you work."
          checked={appSettings.always_on_top}
          onCheckedChange={(v) => void toggleSetting('always_on_top', v)}
          disabled={savingKey === 'always_on_top'}
        />

        <AppToggleRow
          id="app-compact-sidebar"
          label="Compact sidebar rail"
          hint="Use a slim icon rail on the left to maximize space for chat, voice, and Game Booster (shortcut: Ctrl+B)."
          checked={appSettings.compact_sidebar}
          onCheckedChange={(v) => void toggleSetting('compact_sidebar', v)}
          disabled={savingKey === 'compact_sidebar'}
        />

        <AppToggleRow
          id="app-notifications"
          label="Desktop notifications"
          hint="Show subtle feedback notifications for background actions and Game Booster events."
          checked={appSettings.desktop_notifications}
          onCheckedChange={(v) => void toggleSetting('desktop_notifications', v)}
          disabled={savingKey === 'desktop_notifications'}
        />
      </div>

      <Separator className="bg-white/10" />

      <div className="rounded-xl border border-white/10 bg-white/[0.03] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-white">Offline Wake-Word Model (Vosk)</span>
              <Badge className={setupStatus?.vosk_present ? 'border-emerald-400/25 bg-emerald-400/10 text-emerald-200 text-[10px]' : 'border-white/15 bg-white/5 text-white/65 text-[10px]'}>
                {setupStatus?.vosk_present ? 'Installed' : 'Not installed'}
              </Badge>
            </div>
            <p className="mt-1 text-xs text-white/50">
              Kept out of the installer to keep downloads lean. Download once (~40 MB) for offline Vosk wake-word fallback.
            </p>
          </div>
          {!setupStatus?.vosk_present && (
            <Button
              size="sm"
              variant="outline"
              onClick={handleDownloadVosk}
              disabled={voskDownloading}
              className="border-primary/30 bg-primary/10 text-primary hover:bg-primary/20"
            >
              <Download className="mr-2 h-3.5 w-3.5" />
              {voskDownloading ? `${voskDownload.status === 'extracting' ? 'Extracting' : 'Downloading'} ${voskDownload.progress}%` : 'Download Vosk model'}
            </Button>
          )}
        </div>
        {voskDownloading && (
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full bg-primary transition-all duration-300"
              style={{ width: `${Math.max(4, voskDownload.progress || 0)}%` }}
            />
          </div>
        )}
      </div>

      <div className="rounded-xl border border-white/10 bg-white/[0.03] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold text-white">Local Data & Desktop Engine</span>
              {desktopInfo && (
                <Badge className="border-white/10 bg-white/5 text-white/70 text-[10px]">
                  v{desktopInfo.version} · {desktopInfo.is_elevated ? 'Admin' : 'Standard'}
                </Badge>
              )}
            </div>
            <p className="mt-1 text-xs text-white/50 font-mono break-all">
              {desktopInfo?.data_dir || setupStatus?.data_dir || '%APPDATA%\\Aiden'}
            </p>
          </div>
        </div>

        {desktop ? (
          <div className="flex flex-wrap gap-2.5 pt-1">
            <Button
              size="sm"
              variant="outline"
              onClick={() => void desktopActions.openDataDir()}
              className="border-white/10 bg-white/5 text-white hover:bg-white/10"
            >
              <FolderOpen className="mr-2 h-3.5 w-3.5" />
              Open Data Folder
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void desktopActions.openLogsDir()}
              className="border-white/10 bg-white/5 text-white hover:bg-white/10"
            >
              <FileText className="mr-2 h-3.5 w-3.5" />
              Open Logs
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={handleRestartEngine}
              disabled={restarting}
              className="border-white/10 bg-white/5 text-white hover:bg-white/10"
            >
              <RefreshCw className={`mr-2 h-3.5 w-3.5 ${restarting ? 'animate-spin' : ''}`} />
              {restarting ? 'Restarting…' : 'Restart Engine'}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void desktopActions.quit()}
              className="border-rose-400/25 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20 ml-auto"
            >
              <Power className="mr-2 h-3.5 w-3.5" />
              Quit Aiden
            </Button>
          </div>
        ) : (
          <p className="text-xs text-white/45">
            Opened in a web browser. Native window & tray controls apply automatically when running the Aiden Windows desktop app.
          </p>
        )}
      </div>
    </section>
  )
}

export default ApplicationSettingsPanel
