import { useEffect, useState } from 'react'
import { desktopActions, isDesktopApp } from '../lib/desktop'

const STORAGE_KEY = 'aiden-theme'
const SURFACE_KEY = 'aiden-surface'
const DEFAULT_THEME = 'blue'
const DEFAULT_SURFACE = 'normal'
export const surfaces = [
  { id: 'normal', name: 'Normal', description: 'The theme\'s own tinted background' },
  { id: 'amoled', name: 'AMOLED black', description: 'Pure black background; only the accent colour changes.' },
]
// colors: [background, control, accent, accent-2, accent-3] (kept in step with desktop/shared/theme.css)
export const themes = [
  { id: 'blue', name: 'Blue', description: 'Deep navy and the signature Aiden blue', colors: ['#070b14', '#121c30', '#61a4ff', '#4cd9ff', '#9e8fff'] },
  { id: 'phoenix', name: 'Phoenix', description: 'Warm black with ember red, orange and gold', colors: ['#0d0807', '#1f1410', '#ff8a2a', '#ffc94a', '#e8361a'] },
]
// Favicon mark per theme (tile top, tile bottom, glyph); the .ico on disk stays Blue.
const MARKS = { blue: ['#121c30', '#05080f', '#a6edff'], phoenix: ['#1e110a', '#090403', '#ffc94a'] }
function syncFavicon(id) {
  if (typeof document === 'undefined') return
  const [top, bottom, glyph] = MARKS[id] || MARKS.blue
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="t" x1="0" y1="0" x2=".4" y2="1"><stop offset="0" stop-color="${top}"/><stop offset="1" stop-color="${bottom}"/></linearGradient></defs><rect width="64" height="64" rx="19" fill="url(#t)"/><text x="32" y="47" text-anchor="middle" font-family="sans-serif" font-weight="700" font-size="51" fill="${glyph}">a</text></svg>`
  let link = document.querySelector('link[data-aiden-favicon]')
  if (!link) {
    link = document.createElement('link')
    link.rel = 'icon'
    link.type = 'image/svg+xml'
    link.setAttribute('data-aiden-favicon', '')
    document.head.appendChild(link)
  }
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}
// Palettes from earlier releases map onto the two themes.
const LEGACY = { 'aiden-blue': 'blue', midnight: 'blue', studio: 'phoenix' }
// Own keys only, so names like "constructor" never resolve through the prototype.
const legacyOf = id => (Object.prototype.hasOwnProperty.call(LEGACY, id) ? LEGACY[id] : null)

export function normalizeTheme(value) {
  if (typeof value !== 'string') return DEFAULT_THEME
  const id = value.trim().toLowerCase()
  if (themes.some(theme => theme.id === id)) return id
  return legacyOf(id) || DEFAULT_THEME
}
export function getTheme() {
  try { return normalizeTheme(localStorage.getItem(STORAGE_KEY)) }
  catch { return DEFAULT_THEME }
}
export function normalizeSurface(value) {
  if (typeof value !== 'string') return DEFAULT_SURFACE
  const id = value.trim().toLowerCase()
  return surfaces.some(surface => surface.id === id) ? id : DEFAULT_SURFACE
}
// "normal" is the absence of data-surface, so only AMOLED ever sets the attribute.
function setSurfaceAttribute(id) {
  if (id === 'amoled') document.documentElement.dataset.surface = 'amoled'
  else delete document.documentElement.dataset.surface
}
export function getSurface() {
  try {
    const fromUrl = new URLSearchParams(window.location.search).get('surface')
    if (fromUrl) return normalizeSurface(fromUrl)
  } catch { /* ignore */ }
  try { return normalizeSurface(localStorage.getItem(SURFACE_KEY)) }
  catch { return DEFAULT_SURFACE }
}
export function applySurface(id, { persist = true } = {}) {
  if (typeof id !== 'string') return
  const next = normalizeSurface(id)
  setSurfaceAttribute(next)
  try { localStorage.setItem(SURFACE_KEY, next) } catch { /* Still applies for this session. */ }
  window.dispatchEvent(new Event('aiden-theme-change'))
  if (persist && isDesktopApp()) {
    Promise.resolve(desktopActions.saveSettings({ surface: next })).catch(() => {})
  }
}
export function applyTheme(id, { persist = true } = {}) {
  if (typeof id !== 'string') return
  const name = id.trim().toLowerCase()
  if (!themes.some(theme => theme.id === name) && !legacyOf(name)) return
  const next = normalizeTheme(name)
  document.documentElement.dataset.theme = next
  syncFavicon(next)
  try { localStorage.setItem(STORAGE_KEY, next) } catch { /* Still applies for this session. */ }
  window.dispatchEvent(new Event('aiden-theme-change'))
  if (persist && isDesktopApp()) {
    // The desktop app keeps the choice in desktop_settings.json so every window follows it.
    Promise.resolve(desktopActions.saveSettings({ theme: next })).catch(() => {})
  }
}
export function initializeTheme() {
  let raw = null
  try { raw = localStorage.getItem(STORAGE_KEY) } catch { /* ignore */ }
  const legacy = typeof raw === 'string' ? legacyOf(raw.trim().toLowerCase()) : null
  // An old palette id is migrated once (storage and, in the desktop app, the settings file).
  if (legacy) applyTheme(legacy)
  else { const id = getTheme(); document.documentElement.dataset.theme = id; syncFavicon(id) }
  setSurfaceAttribute(getSurface())
}
export default function useTheme() {
  const [theme, setTheme] = useState(getTheme)
  const [surface, setSurface] = useState(getSurface)
  useEffect(() => {
    const update = () => {
      const id = getTheme(); setTheme(id); document.documentElement.dataset.theme = id; syncFavicon(id)
      const next = getSurface(); setSurface(next); setSurfaceAttribute(next)
    }
    window.addEventListener('aiden-theme-change', update)
    window.addEventListener('storage', update)
    return () => { window.removeEventListener('aiden-theme-change', update); window.removeEventListener('storage', update) }
  }, [])
  return { theme, setTheme: applyTheme, surface, setSurface: applySurface }
}
