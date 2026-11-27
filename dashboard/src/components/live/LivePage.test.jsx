import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import LivePage from './LivePage'
import api from '../../lib/api'
import useLiveSession, { micSupported } from '../../hooks/useLiveSession'

jest.mock('../../lib/api', () => ({ getLiveStatus: jest.fn() }))
jest.mock('../../hooks/useLiveSession', () => ({
  __esModule: true,
  default: jest.fn(),
  micSupported: jest.fn(),
  endReasonText: reason => `ended:${reason}`,
}))
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const STATUS = {
  enabled: true, configured: true, active: false, model: 'm-flash',
  models: [{ id: 'm-flash', label: 'Flash' }, { id: 'm-pro', label: 'Pro' }],
  voice: 'Puck', voices: [{ name: 'Puck', note: 'Upbeat' }, { name: 'Kore', note: 'Firm' }],
  limits: { max_session_minutes: 15, idle_timeout_seconds: 60 },
  pricing: { audio_in_per_m: 3, audio_out_per_m: 12, approx_usd_per_minute: 0.04 },
  budget: { day_limit_usd: 2, day_spent_usd: 0.5 },
}
const session = (over = {}) => ({
  status: 'idle', live: false, captions: [], tools: [], confirm: null, usage: null, elapsed: 0, maxSeconds: 0,
  muted: false, error: '', warning: '', endedReason: '', info: {}, levelsRef: { current: { input: 0, output: 0 } },
  start: jest.fn(), stop: jest.fn(), setMuted: jest.fn(), respond: jest.fn(), sendText: jest.fn(), reset: jest.fn(), ...over,
})

let container, root, canvasCalls
const flush = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
const render = async (over, status = STATUS) => {
  const hook = session(over)
  useLiveSession.mockReturnValue(hook)
  api.getLiveStatus.mockResolvedValue(status)
  act(() => root.unmount()); root = createRoot(container)
  await act(async () => root.render(<LivePage />))
  await flush()
  return hook
}
const button = (label, scope = container) => Array.from(scope.querySelectorAll('button')).find(b => (b.getAttribute('aria-label') || b.textContent).trim().startsWith(label))
const radio = text => Array.from(container.querySelectorAll('[role="radio"]')).find(r => r.textContent.startsWith(text))
const press = (key, init = {}) => act(() => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })) })

beforeEach(() => {
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
  jest.clearAllMocks(); micSupported.mockReturnValue(true)
  canvasCalls = []
  const gradient = { addColorStop() {} }
  HTMLCanvasElement.prototype.getContext = jest.fn(() => new Proxy({}, {
    get: (target, key) => (key in target ? target[key] : (...args) => { canvasCalls.push(key); return String(key).startsWith('create') ? gradient : undefined }),
    set: (target, key, value) => { target[key] = value; return true },
  }))
})
afterEach(() => { act(() => root.unmount()); container.remove() })

test('ready state offers Go live and starts with the chosen model and voice', async () => {
  const hook = await render()
  expect(container.textContent).toContain('Talk to Aiden')
  expect(container.textContent).toContain('$0.040')
  expect(container.textContent).toContain('$0.50 of $2.00 today')
  expect(radio('Flash').getAttribute('aria-checked')).toBe('true')
  expect(radio('Puck').getAttribute('aria-checked')).toBe('true')
  act(() => radio('Pro').click())
  act(() => radio('Kore').click())
  act(() => button('Go live').click())
  expect(hook.start).toHaveBeenCalledWith({ model: 'm-pro', voice: 'Kore', deviceId: '' })
})

test('turned off, unconfigured and no-microphone states explain themselves and block Go live', async () => {
  await render({}, { ...STATUS, enabled: false })
  expect(container.textContent).toContain('Live is turned off')
  expect(button('Go live').disabled).toBe(true)

  await render({}, { ...STATUS, configured: false })
  expect(container.textContent).toContain('A Gemini key is needed')
  expect(button('Go live').disabled).toBe(true)

  micSupported.mockReturnValue(false)
  await render()
  expect(container.textContent).toContain('Microphone unavailable here')
  expect(button('Go live').disabled).toBe(true)
})

test('a failed status request offers a retry', async () => {
  useLiveSession.mockReturnValue(session())
  api.getLiveStatus.mockRejectedValueOnce(new Error('down')).mockResolvedValue(STATUS)
  await act(async () => root.render(<LivePage />))
  await flush()
  expect(container.textContent).toContain('Can’t reach Live')
  await act(async () => button('Retry').click())
  await flush()
  expect(container.textContent).not.toContain('Can’t reach Live')
  expect(button('Go live').disabled).toBe(false)
})

test('live state shows the clock and cost, Stop ends the session, mute and shortcuts work', async () => {
  const hook = await render({ status: 'listening', elapsed: 75, maxSeconds: 900, usage: { cost_usd: 0.0123, day_spent_usd: 0.5, day_limit_usd: 2 }, warning: 'Two minutes left.' })
  const capsule = container.querySelector('.lv-capsule')
  expect(capsule.textContent).toContain('01:15')
  expect(capsule.textContent).toContain('/15:00')
  expect(capsule.textContent).toContain('$0.012')
  expect(container.textContent).toContain('Two minutes left.')
  act(() => button('Stop Live session').click())
  expect(hook.stop).toHaveBeenCalledTimes(1)
  act(() => button('Mute microphone').click())
  expect(hook.setMuted).toHaveBeenLastCalledWith(true)
  press(' ')
  expect(hook.setMuted).toHaveBeenCalledTimes(2)
  press('Escape')
  expect(hook.stop).toHaveBeenCalledTimes(2)
})

const armSheet = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 700)) })

test('the confirm sheet starts on Cancel, arms Confirm after a delay, and owns Escape', async () => {
  const confirm = { id: 'c1', summary: 'Shut down this PC', expiresAt: Date.now() + 30000, ttl: 30 }
  const hook = await render({ status: 'thinking', confirm })
  const dialog = container.querySelector('[role="alertdialog"]')
  expect(dialog.textContent).toContain('Shut down this PC')
  expect(document.activeElement.textContent).toContain('Cancel')
  expect(button('Confirm', dialog).disabled).toBe(true)
  act(() => button('Confirm', dialog).click())
  expect(hook.respond).not.toHaveBeenCalled()
  await armSheet()
  expect(button('Confirm', dialog).disabled).toBe(false)
  act(() => button('Confirm', dialog).click())
  expect(hook.respond).toHaveBeenLastCalledWith('c1', true)

  const second = await render({ status: 'thinking', confirm: { ...confirm, id: 'c2' } })
  act(() => button('Cancel', container.querySelector('[role="alertdialog"]')).click())
  expect(second.respond).toHaveBeenLastCalledWith('c2', false)

  const third = await render({ status: 'thinking', confirm: { ...confirm, id: 'c3' } })
  press('Escape')
  expect(third.respond).toHaveBeenLastCalledWith('c3', false)
  expect(third.stop).not.toHaveBeenCalled()
  press('Enter')
  press(' ')
  expect(third.respond).toHaveBeenCalledTimes(1)
  expect(third.setMuted).not.toHaveBeenCalled()
})

test('a long command is shown in full and screen-only approvals say so', async () => {
  const summary = 'run this command: ' + 'echo hello & '.repeat(30) + 'del /q important'
  await render({ status: 'thinking', confirm: { id: 'c9', summary, screenOnly: true, expiresAt: Date.now() + 30000, ttl: 30 } })
  const dialog = container.querySelector('[role="alertdialog"]')
  expect(dialog.textContent).toContain('del /q important')
  expect(dialog.textContent).toContain('Only the Confirm button works')
})

test('tool cards render each status and show failure detail', async () => {
  await render({
    status: 'thinking',
    tools: [
      { id: 't1', name: 'launch_app', label: 'Opening Notepad', status: 'running' },
      { id: 't2', name: 'kill_process', label: 'Closing Chrome', status: 'failed', detail: 'Access denied' },
      { id: 't3', name: 'get_current_time', label: 'Checking the time', status: 'done' },
      { id: 't4', name: 'system_command', label: 'Restart', status: 'needs_confirmation' },
    ],
  })
  const cards = Array.from(container.querySelectorAll('.lv-tool'))
  expect(cards.map(c => c.getAttribute('data-status'))).toEqual(['running', 'failed', 'done', 'needs_confirmation'])
  expect(cards[0].textContent).toContain('Opening Notepad')
  expect(cards[1].textContent).toContain('Access denied')
  expect(cards[2].querySelector('.lv-glyph.is-ok')).not.toBeNull()
  expect(cards[1].querySelector('.lv-glyph.is-bad')).not.toBeNull()
  expect(cards[3].textContent).toContain('Waiting for your OK')
})

test('captions show who spoke and mark interrupted lines', async () => {
  await render({
    status: 'listening',
    captions: [
      { id: 1, role: 'user', text: 'What time is it', final: true },
      { id: 2, role: 'assistant', text: 'It is half past', final: true, interrupted: true },
    ],
  })
  const text = container.querySelector('.lv-captions').textContent
  expect(text).toContain('What time is it')
  expect(text).toContain('cut off')
})

test('ended and error states show the reason and Start again resets and restarts', async () => {
  const ended = await render({ status: 'ended', endedReason: 'time_limit', elapsed: 90, usage: { cost_usd: 0.05 } })
  expect(container.textContent).toContain('ended:time_limit')
  act(() => button('Start again').click())
  expect(ended.reset).toHaveBeenCalled()
  expect(ended.start).toHaveBeenCalledWith({ model: 'm-flash', voice: 'Puck', deviceId: '' })

  await render({ status: 'error', error: 'Microphone permission was denied.' })
  expect(container.querySelector('[role="alert"]').textContent).toContain('Microphone permission was denied.')
  expect(button('Start again')).toBeTruthy()
})

test('reduced motion renders a static orb without canvas errors', async () => {
  const original = window.matchMedia
  const width = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
  const height = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientHeight')
  window.matchMedia = query => ({ matches: query.includes('reduce'), media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 400 })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 400 })
  try {
    await render({ status: 'speaking', muted: true, levelsRef: { current: { input: 0, output: 0.6 } } })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    expect(container.querySelector('canvas')).not.toBeNull()
    expect(canvasCalls).toContain('arc')
    expect(canvasCalls).not.toContain('quadraticCurveTo')
  } finally {
    window.matchMedia = original
    if (width) Object.defineProperty(HTMLElement.prototype, 'clientWidth', width); else delete HTMLElement.prototype.clientWidth
    if (height) Object.defineProperty(HTMLElement.prototype, 'clientHeight', height); else delete HTMLElement.prototype.clientHeight
  }
})
