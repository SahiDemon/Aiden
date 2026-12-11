import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import BoosterPage from './BoosterPage'
import api from '../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

jest.mock('../../lib/api', () => ({
  __esModule: true,
  default: {
    getBoosterStatus: jest.fn(),
    getBoosterApps: jest.fn(),
    getBoosterProfiles: jest.fn(),
    getWatchedGames: jest.fn(),
    getBoosterServices: jest.fn(),
    triggerBoost: jest.fn(),
    triggerRestore: jest.fn(),
    retryBoosterAsAdmin: jest.fn(),
    dismissBoosterApps: jest.fn(),
    updateBoosterSettings: jest.fn(),
    cleanBoosterMemory: jest.fn(),
    upsertBoosterProfile: jest.fn(),
    resetBoosterProfile: jest.fn(),
    activateBoosterProfile: jest.fn(),
  },
}))

jest.mock('react-hot-toast', () => ({
  toast: Object.assign(jest.fn(), { success: jest.fn(), error: jest.fn() }),
}))

const flush = async () => {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

describe('BoosterPage', () => {
  let container
  let root

  beforeEach(() => {
    jest.clearAllMocks()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)

    api.getBoosterStatus.mockResolvedValue({
      active: false,
      active_profile_id: 'gaming',
      summary: { closed_count: 0, suspended_count: 0, eco_count: 0, total_managed: 0, ram_freed_mb: 0 },
      settings: { auto_boost_enabled: true, switch_power_plan: true, only_switch_power_on_ac: true, trim_ram_on_suspend: true },
      protected_extras: ['msiafterburner.exe'],
      memory: { percent: 54, used_gb: 17.2, total_gb: 32, available_gb: 14.8 },
    })
    api.getBoosterApps.mockResolvedValue({
      apps: [
        { key: 'chrome.exe', display_name: 'Google Chrome', pid_count: 8, memory_mb: 1800, cpu_percent: 4.2, category: 'browser', suspend_risk: false },
        { key: 'discord.exe', display_name: 'Discord', pid_count: 4, memory_mb: 420, cpu_percent: 1.1, category: 'chat', suspend_risk: true },
      ],
    })
    api.getBoosterProfiles.mockResolvedValue({
      active_profile_id: 'gaming',
      profiles: [
        { id: 'gaming', name: 'Gaming Boost', description: 'Gaming preset', builtin: true, switch_power_plan: true, app_rules: { 'chrome.exe': 'close', 'discord.exe': 'eco' } },
      ],
    })
    api.getWatchedGames.mockResolvedValue({ games: [] })
    api.getBoosterServices.mockResolvedValue({
      services: [{ name: 'WSearch', label: 'Windows Search Indexer', description: 'Indexing', status: 'running', selected: true }],
    })
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  test('renders RAM gauge, running apps, and triggers boost', async () => {
    api.triggerBoost.mockResolvedValue({
      success: true,
      message: 'Gaming Boost active',
      status: {
        active: true,
        session: { profile_name: 'Gaming Boost', apps: [{ key: 'chrome.exe', display_name: 'Google Chrome', action: 'closed', memory_mb: 1800, restored: false }] },
        summary: { closed_count: 1, suspended_count: 0, eco_count: 0, total_managed: 1, ram_freed_mb: 1800 },
        settings: { auto_boost_enabled: true },
        memory: { percent: 42, used_gb: 13.4, total_gb: 32, available_gb: 18.6 },
      },
    })

    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()

    expect(container.textContent).toContain('Google Chrome')
    expect(container.textContent).toContain('54%')

    const boostBtn = Array.from(container.querySelectorAll('button')).find(b => /Boost PC Now/i.test(b.textContent))
    expect(boostBtn).toBeTruthy()
    await act(async () => {
      boostBtn.click()
    })
    await flush()
    expect(api.triggerBoost).toHaveBeenCalledTimes(1)
  })

  test('restore that ends boost but cannot relaunch an app shows the reason, Retry as admin and Dismiss', async () => {
    const { toast } = require('react-hot-toast')
    api.getBoosterStatus.mockResolvedValue({
      active: true,
      active_profile_id: 'gaming',
      session: {
        profile_name: 'Gaming Boost',
        apps: [{ key: 'mousewithoutborders.exe', display_name: 'MouseWithoutBorders', action: 'closed', memory_mb: 125, restored: false }],
      },
      summary: { closed_count: 1, suspended_count: 0, eco_count: 0, total_managed: 1, ram_freed_mb: 125 },
      settings: { auto_boost_enabled: true },
      memory: { percent: 87, used_gb: 13.2, total_gb: 15.1, available_gb: 1.9 },
    })
    const pending = [{
      key: 'mousewithoutborders.exe', display_name: 'MouseWithoutBorders', action: 'closed',
      restore_error: 'needs Administrator rights', needs_admin: true,
    }]
    const afterStatus = {
      active: false,
      session: null,
      pending_restore: pending,
      elevated: false,
      summary: { closed_count: 0, suspended_count: 0, eco_count: 0, total_managed: 0, ram_freed_mb: 0 },
      settings: { auto_boost_enabled: true },
      memory: { percent: 80, used_gb: 12, total_gb: 15.1, available_gb: 3 },
    }
    api.triggerRestore.mockResolvedValue({
      success: false,
      message: "Boost mode is off. Couldn't restore MouseWithoutBorders (needs Administrator rights). Use Retry as admin.",
      failed: [{ key: 'mousewithoutborders.exe', needs_admin: true }],
      status: afterStatus,
    })
    api.retryBoosterAsAdmin.mockResolvedValue({ success: true, message: 'Done as Administrator: MouseWithoutBorders.', status: { ...afterStatus, pending_restore: [] } })

    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    api.getBoosterStatus.mockResolvedValue(afterStatus)

    const restoreBtn = Array.from(container.querySelectorAll('button')).find(b => /Restore All Apps/i.test(b.textContent))
    await act(async () => {
      restoreBtn.click()
    })
    await flush()

    // Button never sticks on "Restoring…", boost reads as off, and the failure is spelled out.
    expect(container.textContent).not.toContain('Restoring…')
    expect(container.textContent).toContain('Boost PC Now')
    expect(container.textContent).toContain("Couldn't restore 1 item")
    expect(container.textContent).toContain('needs Administrator rights')
    expect(toast.error).toHaveBeenCalled()

    const adminBtn = Array.from(container.querySelectorAll('button')).find(b => /^Retry as admin$/i.test(b.textContent.trim()))
    expect(adminBtn).toBeTruthy()
    api.getBoosterStatus.mockResolvedValue({ ...afterStatus, pending_restore: [] })
    await act(async () => {
      adminBtn.click()
    })
    await flush()
    expect(api.retryBoosterAsAdmin).toHaveBeenCalledWith(['mousewithoutborders.exe'])
    expect(container.textContent).not.toContain("Couldn't restore 1 item")
  })

  test('opens Advanced Settings tab and displays services and protected apps', async () => {
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()

    const settingsTab = Array.from(container.querySelectorAll('button[role="tab"]')).find(b => /Advanced Settings/i.test(b.textContent))
    expect(settingsTab).toBeTruthy()
    await act(async () => {
      settingsTab.click()
    })
    await flush()

    expect(container.textContent).toContain('Advanced Boost & Safety Controls')
    expect(container.textContent).toContain('Windows Search Indexer')
    expect(container.textContent).toContain('msiafterburner.exe')
  })

  const findButton = re => Array.from(container.querySelectorAll('button')).find(b => re.test(b.textContent.trim()))

  test('Clean memory button calls the API and reports the honest message', async () => {
    const { toast } = require('react-hot-toast')
    api.cleanBoosterMemory.mockResolvedValue({
      success: true,
      freed_mb: 900,
      message: 'Freed about 900 MB (cleared the system cache). Most of this is cache Windows refills as needed, so some apps may reload pages.',
    })
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    const btn = findButton(/^Clean memory$/i)
    expect(btn).toBeTruthy()
    await act(async () => {
      btn.click()
    })
    await flush()
    expect(api.cleanBoosterMemory).toHaveBeenCalledTimes(1)
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('reload pages'), expect.anything())
  })

  test('boosted banner stays short, hides apps that were not running, and offers Apply changes', async () => {
    api.getBoosterStatus.mockResolvedValue({
      active: true,
      active_profile_id: 'gaming',
      session: {
        profile_id: 'gaming',
        profile_name: 'Gaming Boost',
        apps: [
          { key: 'chrome.exe', display_name: 'Google Chrome', action: 'closed', memory_mb: 1800, restored: false },
          { key: 'discord.exe', display_name: 'Discord', action: 'eco', memory_mb: 420, restored: false },
        ],
        // Applied before the user added a new rule for discord (now suspend instead of eco).
        applied_rules: { 'chrome.exe': 'close', 'discord.exe': 'eco', 'slack.exe': 'close' },
        last_apply: {
          profile_id: 'gaming', profile_name: 'Gaming Boost', rule_count: 17, skipped_count: 0, already_managed: 0,
          changed: [{ key: 'chrome.exe', display_name: 'Google Chrome', action: 'closed' }, { key: 'discord.exe', display_name: 'Discord', action: 'eco' }],
          not_running: Array.from({ length: 15 }, (_, i) => ({ key: `app${i}.exe`, display_name: `App ${i}`, action: 'close' })),
        },
      },
      summary: { closed_count: 1, suspended_count: 0, eco_count: 1, total_managed: 2, ram_freed_mb: 1800 },
      settings: { auto_boost_enabled: true },
      memory: { percent: 42, used_gb: 13.4, total_gb: 32, available_gb: 18.6 },
    })
    api.getBoosterProfiles.mockResolvedValue({
      active_profile_id: 'gaming',
      profiles: [{ id: 'gaming', name: 'Gaming Boost', builtin: true, switch_power_plan: true, app_rules: { 'chrome.exe': 'close', 'discord.exe': 'suspend' } }],
    })
    api.triggerBoost.mockResolvedValue({ success: true, message: 'ok', changed: [], not_running: [] })

    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()

    expect(container.textContent).toContain('2 apps changed')
    expect(container.textContent).not.toContain("weren't running")
    expect(container.textContent).not.toContain('App 3')
    const apply = findButton(/^Apply changes \(1\)$/)
    expect(apply).toBeTruthy()
    await act(async () => {
      apply.click()
    })
    await flush()
    expect(api.triggerBoost).toHaveBeenCalledWith('gaming', { 'chrome.exe': 'close', 'discord.exe': 'suspend' })
  })

  test('profile editor edits name, rules and power plan, and resets a built-in', async () => {
    api.upsertBoosterProfile.mockResolvedValue({ success: true })
    api.resetBoosterProfile.mockResolvedValue({ success: true, message: 'Gaming Boost reset to its defaults.' })
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    const profilesTab = Array.from(container.querySelectorAll('button[role="tab"]')).find(b => /Profiles/i.test(b.textContent))
    await act(async () => {
      profilesTab.click()
    })
    await flush()
    await act(async () => {
      container.querySelector('button[aria-label="Edit Gaming Boost"]').click()
    })
    const dialog = container.querySelector('[role="dialog"]')
    expect(dialog).toBeTruthy()

    const setInput = (el, value) => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
      setter.call(el, value)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    const nameInput = dialog.querySelector('label.booster-field input')
    await act(async () => {
      setInput(nameInput, 'My Gaming')
    })
    await act(async () => {
      setInput(dialog.querySelector('input[aria-label="App executable"]'), 'obs64')
    })
    await act(async () => {
      dialog.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await act(async () => {
      dialog.querySelector('button[aria-label="Remove discord.exe"]').click()
    })
    await act(async () => {
      dialog.querySelector('button[aria-label="Switch power plan"]').click()
    })
    const save = Array.from(dialog.querySelectorAll('button')).find(b => /Save profile/.test(b.textContent))
    await act(async () => {
      save.click()
    })
    await flush()
    expect(api.upsertBoosterProfile).toHaveBeenCalledWith('gaming', expect.objectContaining({
      name: 'My Gaming',
      switch_power_plan: false,
      app_rules: { 'chrome.exe': 'close', 'obs64.exe': 'close' },
    }))

    await act(async () => {
      container.querySelector('button[aria-label="Edit Gaming Boost"]').click()
    })
    const reset = Array.from(container.querySelectorAll('[role="dialog"] button')).find(b => /Reset to default/.test(b.textContent))
    expect(reset).toBeTruthy()
    await act(async () => {
      reset.click()
    })
    await flush()
    expect(api.resetBoosterProfile).toHaveBeenCalledWith('gaming')
  })

  test('shows an Admin mode pill only when the backend is not elevated', async () => {
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    expect(container.textContent).toContain('Admin mode off')

    api.getBoosterStatus.mockResolvedValue({
      active: false, active_profile_id: 'gaming', elevated: true,
      summary: { closed_count: 0, suspended_count: 0, eco_count: 0, total_managed: 0, ram_freed_mb: 0 },
      settings: { auto_boost_enabled: true }, memory: { percent: 50, used_gb: 8, total_gb: 16, available_gb: 8 },
    })
    await act(async () => {
      const refresh = Array.from(container.querySelectorAll('button')).find(b => /Refresh apps/.test(b.textContent))
      refresh.click()
    })
    await flush()
    expect(container.textContent).not.toContain('Admin mode off')
  })

  test('boost summary only shows what needs attention: protected apps, not the power plan or memory text', async () => {
    api.getBoosterStatus.mockResolvedValue({
      active: true, active_profile_id: 'gaming', elevated: true,
      session: {
        profile_id: 'gaming', profile_name: 'Gaming Boost', applied_rules: {}, apps: [],
        last_apply: { profile_name: 'Gaming Boost', rule_count: 3, skipped_count: 0, changed: [], not_running: [] },
      },
      last_boost_summary: {
        protected: [{ key: 'explorer.exe', display_name: 'explorer.exe', action: 'close' }],
        power_plan: { changed: true, name: 'High performance' },
        memory_clean: { message: 'Freed about 1.2 GB (cleared standby list).' },
      },
      summary: { closed_count: 0, suspended_count: 0, eco_count: 0, total_managed: 0, ram_freed_mb: 0 },
      settings: { auto_boost_enabled: true }, memory: { percent: 50, used_gb: 8, total_gb: 16, available_gb: 8 },
    })
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    expect(container.textContent).toContain('Skipped on purpose (protected): explorer.exe')
    expect(container.textContent).not.toContain('switched to High performance')
    expect(container.textContent).not.toContain('Freed about 1.2 GB')
  })

  const activeStatus = (extra = {}) => ({
    active: true, active_profile_id: 'gaming', elevated: true,
    summary: { closed_count: 0, suspended_count: 0, eco_count: 0, total_managed: 0, ram_freed_mb: 0 },
    settings: { auto_boost_enabled: true }, memory: { percent: 50, used_gb: 8, total_gb: 16, available_gb: 8 },
    ...extra,
  })

  test('an app kept for this boost does not come back as a pending rule after the refresh', async () => {
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    const keep = container.querySelector('[role="group"][aria-label="Action for Google Chrome"] button')
    expect(keep.textContent).toMatch(/Keep/)
    await act(async () => {
      keep.click()
    })
    api.getBoosterStatus.mockResolvedValue(activeStatus({
      session: {
        profile_id: 'gaming', profile_name: 'Gaming Boost', apps: [], applied_rules: { 'discord.exe': 'eco' },
        last_apply: { profile_name: 'Gaming Boost', rule_count: 1, changed: [], not_running: [] },
      },
    }))
    api.triggerBoost.mockResolvedValue({ success: true, message: 'ok', changed: [{}], not_running: [] })
    await act(async () => {
      findButton(/Boost PC Now/i).click()
    })
    await flush()
    expect(api.triggerBoost).toHaveBeenCalledWith('gaming', { 'discord.exe': 'eco' })
    expect(findButton(/^Apply changes/)).toBeFalsy()
  })

  test('a rule that matched nothing at boost time becomes pending once its app is running', async () => {
    api.getBoosterStatus.mockResolvedValue(activeStatus({
      session: {
        profile_id: 'gaming', profile_name: 'Gaming Boost', apps: [],
        applied_rules: { 'chrome.exe': 'close', 'discord.exe': 'eco' },
        last_apply: {
          profile_name: 'Gaming Boost', rule_count: 2, changed: [{ key: 'discord.exe', display_name: 'Discord', action: 'eco' }],
          not_running: [{ key: 'chrome.exe', display_name: 'Google Chrome', action: 'close' }],
        },
      },
    }))
    await act(async () => {
      root.render(<BoosterPage connected={true} />)
    })
    await flush()
    // chrome.exe is in the running-apps list now, so the copy "press Apply changes" is true.
    expect(findButton(/^Apply changes \(1\)$/)).toBeTruthy()
  })
})
