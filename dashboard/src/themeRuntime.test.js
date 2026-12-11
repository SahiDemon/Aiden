import fs from 'fs'
import path from 'path'

// desktop/shared/theme.js runs in the overlay, splash and update windows before first paint.
const source = fs.readFileSync(path.resolve(__dirname, '../../desktop/shared/theme.js'), 'utf8')
const flush = () => new Promise(resolve => setTimeout(resolve, 0))

function boot(invoke) {
  if (invoke) window.__TAURI_INTERNALS__ = { invoke }
  // eslint-disable-next-line no-new-func
  new Function(source)()
  return window.AidenTheme
}

beforeEach(() => {
  localStorage.clear()
  document.documentElement.removeAttribute('data-theme')
  document.documentElement.removeAttribute('data-surface')
  window.history.replaceState({}, '', '/')
  delete window.__TAURI_INTERNALS__
  delete window.AidenTheme
})

test('a legacy "studio" cache migrates to Phoenix in the settings file instead of being overwritten', async () => {
  localStorage.setItem('aiden-theme', 'studio')
  const invoke = jest.fn((command, args) =>
    Promise.resolve(command === 'desktop_save_settings' ? { theme: args.updates.theme } : { theme: 'blue' }))
  const theme = boot(invoke)
  expect(theme.current()).toBe('phoenix')
  await flush()
  expect(invoke).toHaveBeenCalledWith('desktop_save_settings', { updates: { theme: 'phoenix' } })
  expect(invoke).not.toHaveBeenCalledWith('desktop_get_settings', expect.anything())
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
  expect(document.documentElement.getAttribute('data-theme')).toBe('phoenix')
})

test('without a legacy cache the settings file wins', async () => {
  localStorage.setItem('aiden-theme', 'blue')
  const invoke = jest.fn(() => Promise.resolve({ theme: 'phoenix' }))
  const theme = boot(invoke)
  await flush()
  expect(invoke).toHaveBeenCalledWith('desktop_get_settings', {})
  expect(theme.current()).toBe('phoenix')
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
})

test('prototype names never become a theme', () => {
  localStorage.setItem('aiden-theme', 'constructor')
  const theme = boot()
  expect(theme.current()).toBe('blue')
  expect(theme.normalize('__proto__')).toBe('blue')
  expect(document.documentElement.getAttribute('data-theme')).toBe('blue')
})

test('AMOLED surface comes from the cache, applies data-surface and leaves the theme alone', () => {
  localStorage.setItem('aiden-theme', 'phoenix')
  localStorage.setItem('aiden-surface', 'amoled')
  const theme = boot()
  expect(theme.surface()).toBe('amoled')
  expect(document.documentElement.getAttribute('data-surface')).toBe('amoled')
  expect(document.documentElement.getAttribute('data-theme')).toBe('phoenix')
})

test('invalid or prototype surface names fall back to normal with no attribute', () => {
  localStorage.setItem('aiden-surface', 'constructor')
  const theme = boot()
  expect(theme.surface()).toBe('normal')
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  expect(theme.normalizeSurface('__proto__')).toBe('normal')
  expect(theme.normalizeSurface(' AMOLED ')).toBe('amoled')
})

test('?surface= overrides the cache and the settings file', async () => {
  localStorage.setItem('aiden-surface', 'normal')
  window.history.replaceState({}, '', '/?surface=amoled')
  const invoke = jest.fn(() => Promise.resolve({ theme: 'blue', surface: 'normal' }))
  const theme = boot(invoke)
  await flush()
  expect(theme.surface()).toBe('amoled')
  expect(document.documentElement.getAttribute('data-surface')).toBe('amoled')
})

test('the settings file, settings-updated events and storage events keep the surface in sync', async () => {
  const invoke = jest.fn(() => Promise.resolve({ theme: 'blue', surface: 'amoled' }))
  const theme = boot(invoke)
  await flush()
  expect(theme.surface()).toBe('amoled')
  expect(localStorage.getItem('aiden-surface')).toBe('amoled')
  window.dispatchEvent(new CustomEvent('aiden-desktop', { detail: { type: 'settings-updated', settings: { theme: 'blue', surface: 'normal' } } }))
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  expect(localStorage.getItem('aiden-surface')).toBe('normal')
  window.dispatchEvent(new StorageEvent('storage', { key: 'aiden-surface', newValue: 'amoled' }))
  expect(document.documentElement.getAttribute('data-surface')).toBe('amoled')
  window.dispatchEvent(new StorageEvent('storage', { key: 'aiden-surface', newValue: 'neon' }))
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
})
