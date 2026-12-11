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
