/* Aiden theme runtime for the static windows (overlay, splash, update).
   Loaded synchronously in <head> so data-theme is set before first paint.
   Source of truth when running in the desktop app is desktop_settings.json; the
   `aiden-theme` localStorage key (shared by every Tauri window) is the instant cache.
   `surface` ("normal" or "amoled") is independent of the theme and works the same way
   (`aiden-surface`, data-surface on <html>; absent when normal). */
;(() => {
  'use strict'
  var KEY = 'aiden-theme'
  var SURFACE_KEY = 'aiden-surface'
  var SURFACES = ['normal', 'amoled']
  var THEMES = ['blue', 'phoenix']
  var LEGACY = { 'aiden-blue': 'blue', midnight: 'blue', studio: 'phoenix' }
  // own keys only, so names like "constructor" never resolve through the prototype
  function legacyOf(name) {
    return Object.prototype.hasOwnProperty.call(LEGACY, name) ? LEGACY[name] : null
  }
  var root = document.documentElement
  var listeners = []
  var current = 'blue'
  var currentSurface = 'normal'

  function normalize(value) {
    var name = typeof value === 'string' ? value.trim().toLowerCase() : ''
    if (THEMES.indexOf(name) !== -1) return name
    return legacyOf(name) || 'blue'
  }

  function normalizeSurface(value) {
    var name = typeof value === 'string' ? value.trim().toLowerCase() : ''
    return SURFACES.indexOf(name) !== -1 ? name : 'normal'
  }

  function setSurfaceAttr(name) {
    if (name === 'amoled') root.setAttribute('data-surface', 'amoled')
    else root.removeAttribute('data-surface')
  }

  var forced = false
  var forcedSurface = false

  function read() {
    try {
      var fromUrl = new URLSearchParams(location.search).get('theme')
      if (fromUrl) { forced = true; return normalize(fromUrl) }
    } catch (e) { /* ignore */ }
    try { return normalize(localStorage.getItem(KEY)) } catch (e) { return 'blue' }
  }

  function readSurface() {
    try {
      var fromUrl = new URLSearchParams(location.search).get('surface')
      if (fromUrl) { forcedSurface = true; return normalizeSurface(fromUrl) }
    } catch (e) { /* ignore */ }
    try { return normalizeSurface(localStorage.getItem(SURFACE_KEY)) } catch (e) { return 'normal' }
  }

  function applySurface(name, opts) {
    var next = normalizeSurface(name)
    var changed = next !== currentSurface
    currentSurface = next
    setSurfaceAttr(next)
    if (opts && opts.persist) {
      try { localStorage.setItem(SURFACE_KEY, next) } catch (e) { /* ignore */ }
    }
    if (changed) listeners.slice().forEach(function (fn) { try { fn(current) } catch (e) { /* ignore */ } })
    return next
  }

  function apply(name, opts) {
    var next = normalize(name)
    var changed = next !== current
    current = next
    root.setAttribute('data-theme', next)
    if (opts && opts.persist) {
      try { localStorage.setItem(KEY, next) } catch (e) { /* ignore */ }
    }
    if (changed) listeners.slice().forEach(function (fn) { try { fn(next) } catch (e) { /* ignore */ } })
    return next
  }

  function invoke(command, args) {
    var internals = window.__TAURI_INTERNALS__
    if (internals && typeof internals.invoke === 'function') return internals.invoke(command, args || {})
    var core = window.__TAURI__ && window.__TAURI__.core
    if (core && typeof core.invoke === 'function') return core.invoke(command, args || {})
    return Promise.reject(new Error('not in tauri'))
  }

  current = read()
  root.setAttribute('data-theme', current)
  currentSurface = readSurface()
  setSurfaceAttr(currentSurface)

  window.AidenTheme = {
    current: function () { return current },
    apply: apply,
    surface: function () { return currentSurface },
    applySurface: applySurface,
    normalizeSurface: normalizeSurface,
    normalize: normalize,
    onChange: function (fn) { if (typeof fn === 'function') listeners.push(fn) },
  }

  window.addEventListener('aiden-desktop', function (event) {
    var detail = event && event.detail
    if (detail && detail.type === 'settings-updated' && detail.settings) {
      if (detail.settings.theme) apply(detail.settings.theme, { persist: true })
      if (detail.settings.surface) applySurface(detail.settings.surface, { persist: true })
    }
  })
  window.addEventListener('storage', function (event) {
    if (event.key === KEY) apply(event.newValue, {})
    if (event.key === SURFACE_KEY) applySurface(event.newValue, {})
  })

  // A palette id from an earlier release still in the shared cache (e.g. "studio") is the
  // user's last choice: migrate it into the settings file instead of letting the file's
  // default ("blue") overwrite it. Every window may do this; the write is idempotent.
  function cachedLegacy() {
    try {
      var raw = localStorage.getItem(KEY)
      return typeof raw === 'string' ? legacyOf(raw.trim().toLowerCase()) : null
    } catch (e) { return null }
  }

  // Confirm against the settings file in the background (no-op in a plain browser).
  if (!forced) try {
    var migrated = cachedLegacy()
    var confirm = migrated
      ? invoke('desktop_save_settings', { updates: { theme: migrated } })
      : invoke('desktop_get_settings')
    confirm.then(function (settings) {
      apply(settings && settings.theme ? settings.theme : migrated || current, { persist: true })
      if (!forcedSurface && settings && settings.surface) applySurface(settings.surface, { persist: true })
    }, function () { /* keep the cached theme */ })
  } catch (e) { /* ignore */ }
})()
