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
})
