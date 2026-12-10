import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import DesktopTitlebar from './DesktopTitlebar'
import ApplicationSettingsPanel from '../settings/ApplicationSettingsPanel'
import FirstRunWizard from '../onboarding/FirstRunWizard'
import api from '../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

jest.mock('../../lib/api', () => ({
  getDesktopSettings: jest.fn(),
  updateDesktopSettings: jest.fn(),
  getSetupStatus: jest.fn(),
  downloadVoskModel: jest.fn(),
}))
jest.mock('react-hot-toast', () => ({ toast: { success: jest.fn(), error: jest.fn() } }))

let container
let root

beforeEach(() => {
  jest.clearAllMocks()
  delete window.__TAURI_INTERNALS__
  delete window.__AIDEN_DESKTOP__
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  delete window.__TAURI_INTERNALS__
  delete window.__AIDEN_DESKTOP__
})

test('DesktopTitlebar stays hidden in normal web browser mode', async () => {
  await act(async () => {
    root.render(
      <DesktopTitlebar
        mode="chat"
        connected
        voiceStatus="idle"
        minimizeToTrayOnClose
      />
    )
  })
  expect(container.querySelector('.desktop-titlebar')).toBeNull()
})

test('DesktopTitlebar renders native controls and invokes Tauri window commands in desktop mode', async () => {
  const invoke = jest.fn().mockResolvedValue(null)
  window.__TAURI_INTERNALS__ = { invoke }

  await act(async () => {
    root.render(
      <DesktopTitlebar
        mode="booster"
        connected
        voiceStatus="idle"
        boosterActive
        maximized={false}
        compactSidebar={false}
        alwaysOnTop={false}
        minimizeToTrayOnClose
        onTogglePanel={jest.fn()}
        onOpenSettings={jest.fn()}
        onToggleCompactSidebar={jest.fn()}
        onToggleAlwaysOnTop={jest.fn()}
      />
    )
  })

  expect(container.querySelector('.desktop-titlebar')).not.toBeNull()
  expect(container.textContent).toContain('Game Booster')
  expect(container.textContent).toContain('Boosted')

  await act(async () => {
    container.querySelector('[aria-label="Minimize window"]').click()
    container.querySelector('[aria-label="Maximize window"]').click()
    container.querySelector('[aria-label="Minimize to system tray"]').click()
  })

  expect(invoke).toHaveBeenCalledWith('desktop_minimize', {})
  expect(invoke).toHaveBeenCalledWith('desktop_toggle_maximize', {})
  expect(invoke).toHaveBeenCalledWith('desktop_close', {})
})

test('ApplicationSettingsPanel persists minimize-to-tray-on-startup setting', async () => {
  const invoke = jest.fn().mockImplementation((cmd) => {
    if (cmd === 'desktop_get_settings') {
      return Promise.resolve({
        minimize_to_tray_on_startup: false,
        minimize_to_tray_on_close: true,
        show_splash_screen: true,
        launch_at_startup: false,
        always_on_top: false,
        compact_sidebar: false,
        desktop_notifications: true,
        start_sound_enabled: true,
      })
    }
    if (cmd === 'desktop_get_info') {
      return Promise.resolve({ version: '2.0.0', data_dir: 'C:\\Users\\Test\\AppData\\Roaming\\Aiden', is_elevated: true, startup_task_installed: false })
    }
    return Promise.resolve({})
  })
  window.__TAURI_INTERNALS__ = { invoke }
  api.getDesktopSettings.mockResolvedValue({ success: true, settings: { minimize_to_tray_on_startup: false } })
  api.updateDesktopSettings.mockResolvedValue({ success: true, settings: { minimize_to_tray_on_startup: true } })
  api.getSetupStatus.mockResolvedValue({ vosk_present: false, vosk_download: { status: 'idle', progress: 0 } })

  const onChange = jest.fn()
  await act(async () => {
    root.render(<ApplicationSettingsPanel onDesktopSettingsChange={onChange} />)
  })

  const toggle = container.querySelector('[aria-label="Minimize to tray on startup"]')
  expect(toggle).not.toBeNull()
  await act(async () => {
    toggle.click()
  })

  expect(invoke).toHaveBeenCalledWith('desktop_save_settings', { updates: { minimize_to_tray_on_startup: true } })
  expect(api.updateDesktopSettings).toHaveBeenCalledWith({ minimize_to_tray_on_startup: true })
  expect(onChange).toHaveBeenCalled()
})

test('ApplicationSettingsPanel preserves Tauri save even if backend sync fails during restart', async () => {
  const invoke = jest.fn().mockImplementation((cmd) => {
    if (cmd === 'desktop_get_settings') {
      return Promise.resolve({
        minimize_to_tray_on_startup: false,
        minimize_to_tray_on_close: true,
        show_splash_screen: true,
        launch_at_startup: false,
        always_on_top: false,
        compact_sidebar: false,
        desktop_notifications: true,
        start_sound_enabled: true,
      })
    }
    if (cmd === 'desktop_get_info') {
      return Promise.resolve({ version: '2.0.0', data_dir: 'C:\\Aiden', is_elevated: false, startup_task_installed: false })
    }
    return Promise.resolve({})
  })
  window.__TAURI_INTERNALS__ = { invoke }
  api.getDesktopSettings.mockResolvedValue({ success: true, settings: { minimize_to_tray_on_startup: false } })
  api.updateDesktopSettings.mockRejectedValue(new Error('Backend restarting'))
  api.getSetupStatus.mockResolvedValue({ vosk_present: true, vosk_download: { status: 'done', progress: 100 } })

  const onChange = jest.fn()
  await act(async () => {
    root.render(<ApplicationSettingsPanel onDesktopSettingsChange={onChange} />)
  })

  const toggle = container.querySelector('[aria-label="Minimize to tray on startup"]')
  await act(async () => {
    toggle.click()
  })

  expect(invoke).toHaveBeenCalledWith('desktop_save_settings', { updates: { minimize_to_tray_on_startup: true } })
  expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ minimize_to_tray_on_startup: true }))
})

test('FirstRunWizard validates required Step 1 fields before advancing to Step 2', async () => {
  await act(async () => {
    root.render(<FirstRunWizard missingKeys={['GEMINI_API_KEY']} />)
  })

  const continueBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent.includes('Continue'))
  expect(continueBtn).toBeTruthy()

  await act(async () => {
    continueBtn.click()
  })

  expect(container.querySelector('[role="alert"]')?.textContent).toContain('Gemini API key')
  expect(container.textContent).not.toContain('Save & Launch Aiden')
})
