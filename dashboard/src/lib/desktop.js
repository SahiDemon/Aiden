const DEFAULT_DESKTOP_API_ORIGIN = 'http://127.0.0.1:5000'
const DEFAULT_DESKTOP_WS_ORIGIN = 'ws://127.0.0.1:5000'

export const DEFAULT_DESKTOP_SETTINGS = {
  minimize_to_tray_on_startup: false,
  minimize_to_tray_on_close: true,
  show_splash_screen: true,
  show_voice_overlay: true,
  show_startup_animation: true,
  launch_at_startup: false,
  always_on_top: false,
  compact_sidebar: false,
  desktop_notifications: true,
  start_sound_enabled: true,
  theme: 'blue',
  surface: 'normal',
}

export function isDesktopApp() {
  return Boolean(
    typeof window !== 'undefined' &&
      (window.__TAURI_INTERNALS__ || window.__TAURI__ || window.__AIDEN_DESKTOP__ === true)
  )
}

export function backendHttpOrigin() {
  if (!isDesktopApp()) return ''
  return (window.__AIDEN_API_ORIGIN__ || DEFAULT_DESKTOP_API_ORIGIN).replace(/\/$/, '')
}

export function backendWsOrigin() {
  if (isDesktopApp()) {
    return (window.__AIDEN_WS_ORIGIN__ || DEFAULT_DESKTOP_WS_ORIGIN).replace(/\/$/, '')
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const host = window.location.hostname
  const portStr = window.location.port ? `:${window.location.port}` : ''
  return `${protocol}//${host}${portStr}`
}

export async function tauriInvoke(command, args = {}) {
  if (typeof window === 'undefined') return null
  const internals = window.__TAURI_INTERNALS__
  if (internals && typeof internals.invoke === 'function') {
    return internals.invoke(command, args)
  }
  const core = window.__TAURI__?.core
  if (core && typeof core.invoke === 'function') {
    return core.invoke(command, args)
  }
  return null
}

export function onDesktopEvent(handler) {
  if (typeof window === 'undefined') return () => {}
  const listener = (event) => {
    if (event?.detail) handler(event.detail)
  }
  window.addEventListener('aiden-desktop', listener)
  return () => window.removeEventListener('aiden-desktop', listener)
}

let pendingOriginPromise = null

export function isBackendOriginReady() {
  if (!isDesktopApp()) return true
  return Boolean(
    typeof window !== 'undefined' &&
      (window.__AIDEN_ORIGIN_RESOLVED__ === true || window.__AIDEN_WS_ORIGIN__)
  )
}

export function applyBackendOrigin(origin, { emit = true, reason = 'resolved' } = {}) {
  if (typeof window === 'undefined' || !origin) return
  const rawHttp = typeof origin.http_origin === 'string' ? origin.http_origin.replace(/\/$/, '') : ''
  const rawWs = typeof origin.ws_origin === 'string' ? origin.ws_origin.replace(/\/$/, '') : ''
  const httpOrigin = rawHttp || (rawWs ? rawWs.replace(/^ws/i, 'http') : '')
  const wsOrigin = rawWs || (rawHttp ? rawHttp.replace(/^http/i, 'ws') : '')

  if (httpOrigin) window.__AIDEN_API_ORIGIN__ = httpOrigin
  if (wsOrigin) window.__AIDEN_WS_ORIGIN__ = wsOrigin
  if (httpOrigin || wsOrigin) window.__AIDEN_ORIGIN_RESOLVED__ = true

  if (emit) {
    window.dispatchEvent(
      new CustomEvent('aiden-desktop', {
        detail: {
          type: 'backend-origin-ready',
          http_origin: backendHttpOrigin(),
          ws_origin: backendWsOrigin(),
          port: origin.port,
          reason,
        },
      })
    )
  }
}

export function ensureBackendOrigin() {
  if (!isDesktopApp() || isBackendOriginReady()) {
    return Promise.resolve({
      http_origin: backendHttpOrigin(),
      ws_origin: backendWsOrigin(),
    })
  }
  if (!pendingOriginPromise) {
    let invocation
    try {
      invocation = tauriInvoke('desktop_get_backend_origin')
    } catch (err) {
      invocation = Promise.reject(err)
    }
    pendingOriginPromise = Promise.resolve(invocation)
      .then((origin) => {
        if (origin && (origin.http_origin || origin.ws_origin)) {
          applyBackendOrigin(origin, { emit: true, reason: 'resolved' })
        } else if (typeof window !== 'undefined') {
          window.__AIDEN_ORIGIN_RESOLVED__ = true
        }
        return {
          http_origin: backendHttpOrigin(),
          ws_origin: backendWsOrigin(),
        }
      })
      .catch(() => {
        if (typeof window !== 'undefined') {
          window.__AIDEN_ORIGIN_RESOLVED__ = true
        }
        return {
          http_origin: backendHttpOrigin(),
          ws_origin: backendWsOrigin(),
        }
      })
      .finally(() => {
        pendingOriginPromise = null
      })
  }
  return pendingOriginPromise
}

export const desktopActions = {
  minimize: () => tauriInvoke('desktop_minimize'),
  toggleMaximize: () => tauriInvoke('desktop_toggle_maximize'),
  close: () => tauriInvoke('desktop_close'),
  hideToTray: () => tauriInvoke('desktop_hide_to_tray'),
  startDragging: () => tauriInvoke('desktop_start_dragging'),
  getInfo: () => tauriInvoke('desktop_get_info'),
  getBackendOrigin: () => tauriInvoke('desktop_get_backend_origin'),
  getSettings: () => tauriInvoke('desktop_get_settings'),
  saveSettings: (updates) => tauriInvoke('desktop_save_settings', { updates }),
  restartBackend: () => tauriInvoke('desktop_restart_backend'),
  openDataDir: () => tauriInvoke('desktop_open_data_dir'),
  openLogsDir: () => tauriInvoke('desktop_open_logs_dir'),
  enableAdminMode: () => tauriInvoke('desktop_enable_admin_mode'),
  disableAdminMode: () => tauriInvoke('desktop_disable_admin_mode'),
  quit: () => tauriInvoke('desktop_quit'),
}
