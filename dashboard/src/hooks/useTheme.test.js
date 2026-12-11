import { applySurface, applyTheme, getSurface, getTheme, initializeTheme, normalizeSurface, normalizeTheme, surfaces, themes } from './useTheme'

beforeEach(() => {
  localStorage.clear()
  delete document.documentElement.dataset.theme
  delete document.documentElement.dataset.surface
  delete window.__TAURI_INTERNALS__
  window.history.replaceState({}, '', '/')
})
afterEach(() => { delete window.__TAURI_INTERNALS__ })

test('there are exactly two themes, Blue first', () => {
  expect(themes.map(theme => theme.id)).toEqual(['blue', 'phoenix'])
})

test('theme choices persist and survive initialization', () => {
  applyTheme('phoenix')
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(getTheme()).toBe('phoenix')
  document.documentElement.dataset.theme = 'blue'
  initializeTheme()
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  applyTheme('blue')
  expect(localStorage.getItem('aiden-theme')).toBe('blue')
})

test('nothing saved or an invalid value falls back to Blue', () => {
  initializeTheme()
  expect(document.documentElement.dataset.theme).toBe('blue')
  localStorage.setItem('aiden-theme', 'invalid')
  expect(getTheme()).toBe('blue')
  applyTheme('phoenix')
  applyTheme('invalid')
  applyTheme(42)
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(normalizeTheme(null)).toBe('blue')
})

test('legacy palette ids migrate: aiden-blue and midnight to blue, studio to phoenix', () => {
  expect(normalizeTheme('aiden-blue')).toBe('blue')
  expect(normalizeTheme('midnight')).toBe('blue')
  expect(normalizeTheme('studio')).toBe('phoenix')
  localStorage.setItem('aiden-theme', 'studio')
  initializeTheme()
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
})

test('the desktop app saves the choice to desktop settings; persist:false does not', () => {
  const invoke = jest.fn().mockResolvedValue({})
  window.__TAURI_INTERNALS__ = { invoke }
  applyTheme('phoenix')
  expect(invoke).toHaveBeenCalledWith('desktop_save_settings', { updates: { theme: 'phoenix' } })
  invoke.mockClear()
  applyTheme('blue', { persist: false })
  expect(invoke).not.toHaveBeenCalled()
  expect(document.documentElement.dataset.theme).toBe('blue')
})

test('a plain browser never calls the desktop bridge', () => {
  applyTheme('phoenix')
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
})

test('prototype names like constructor are not themes', () => {
  expect(normalizeTheme('constructor')).toBe('blue')
  expect(normalizeTheme('__proto__')).toBe('blue')
  localStorage.setItem('aiden-theme', 'toString')
  expect(getTheme()).toBe('blue')
  applyTheme('phoenix')
  applyTheme('constructor')
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
})

test('surfaces are Normal and AMOLED black, Normal first', () => {
  expect(surfaces.map(surface => surface.id)).toEqual(['normal', 'amoled'])
  expect(surfaces[1].name).toBe('AMOLED black')
})

test('AMOLED sets data-surface, persists, and Normal removes it again without touching the theme', () => {
  applyTheme('phoenix')
  applySurface('amoled')
  expect(document.documentElement.dataset.surface).toBe('amoled')
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(localStorage.getItem('aiden-surface')).toBe('amoled')
  expect(getSurface()).toBe('amoled')
  document.documentElement.removeAttribute('data-surface')
  initializeTheme()
  expect(document.documentElement.dataset.surface).toBe('amoled')
  applySurface('normal')
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  expect(localStorage.getItem('aiden-surface')).toBe('normal')
  expect(document.documentElement.dataset.theme).toBe('phoenix')
})

test('an invalid or missing surface falls back to normal', () => {
  initializeTheme()
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  localStorage.setItem('aiden-surface', 'constructor')
  expect(getSurface()).toBe('normal')
  expect(normalizeSurface(null)).toBe('normal')
  expect(normalizeSurface('neon')).toBe('normal')
  expect(normalizeSurface(' AMOLED ')).toBe('amoled')
  applySurface('amoled')
  applySurface('neon')
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  applySurface(42)
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
})

test('?surface= overrides the stored value', () => {
  localStorage.setItem('aiden-surface', 'normal')
  window.history.replaceState({}, '', '/?surface=amoled')
  expect(getSurface()).toBe('amoled')
  initializeTheme()
  expect(document.documentElement.dataset.surface).toBe('amoled')
})

test('the desktop app saves the surface to desktop settings; persist:false does not', () => {
  const invoke = jest.fn().mockResolvedValue({})
  window.__TAURI_INTERNALS__ = { invoke }
  applySurface('amoled')
  expect(invoke).toHaveBeenCalledWith('desktop_save_settings', { updates: { surface: 'amoled' } })
  invoke.mockClear()
  applySurface('normal', { persist: false })
  expect(invoke).not.toHaveBeenCalled()
})
