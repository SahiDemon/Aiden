import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import ScheduledActionCard from './ScheduledActionCard'
import ChatTimerCard from './ChatTimerCard'
import api from '../../lib/api'
import { formatCountdown, statusOf, stepsOf } from '../../lib/schedule'

jest.mock('../../lib/api', () => ({ __esModule: true, default: { getTimer: jest.fn() } }))
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let container, root
const render = async element => { await act(async () => root.render(element)) }
const steps = [
  { label: 'Switch audio to speakers' }, { label: 'Play Spotify' },
  { label: 'Set Spotify volume to 100%' }, { label: 'Turn the fan off' }, { label: 'Lock the PC' },
]
const waiting = (seconds = 30) => ({
  id: 't1', status: 'active', duration_seconds: 30, steps,
  scheduled_time: new Date(Date.now() + seconds * 1000).toISOString(),
})

beforeEach(() => {
  jest.useFakeTimers()
  api.getTimer.mockReset()
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
})
afterEach(() => { act(() => root.unmount()); container.remove(); jest.useRealTimers() })

test('a waiting schedule lists every step in words, counts down and can be cancelled', async () => {
  const onCancel = jest.fn().mockResolvedValue()
  await render(<ScheduledActionCard timer={waiting(30)} onCancel={onCancel} />)
  const labels = [...container.querySelectorAll('.step-label')].map(node => node.textContent)
  expect(labels).toEqual(steps.map(step => step.label))
  expect(container.textContent).toContain('Scheduled · 5 steps')
  expect(container.querySelector('.schedule-status').textContent).toContain('Waiting')
  expect(container.querySelector('.schedule-countdown').textContent).toBe('0:30')
  expect(container.querySelector('.schedule-due').textContent).toMatch(/^At /)

  await act(async () => { jest.advanceTimersByTime(5000) })
  expect(container.querySelector('.schedule-countdown').textContent).toBe('0:25')

  await act(async () => { container.querySelector('.schedule-cancel').click() })
  expect(onCancel).toHaveBeenCalledWith('t1')
})

test('a finished schedule shows each step outcome and names the failed step', async () => {
  const timer = {
    ...waiting(-5), status: 'failed', error_message: 'Failed: Turn the fan off (The fan is offline.)',
    steps: [{ label: 'Play Spotify', state: 'done' }, { label: 'Turn the fan off', state: 'failed', detail: 'The fan is offline.' }],
  }
  await render(<ScheduledActionCard timer={timer} onCancel={jest.fn()} />)
  expect(container.querySelector('.schedule-status').textContent).toContain('Failed')
  expect(container.querySelector('.step-failed').textContent).toContain('The fan is offline.')
  expect(container.querySelector('.step-done')).not.toBeNull()
  expect(container.querySelector('.schedule-cancel')).toBeNull()
  expect(container.querySelector('.schedule-countdown')).toBeNull()
})

test('running and cancelled states', async () => {
  await render(<ScheduledActionCard timer={{ ...waiting(), status: 'running', steps: [{ label: 'Play Spotify', state: 'done' }, { label: 'Lock the PC' }] }} />)
  expect(container.querySelector('.schedule-status').textContent).toContain('Running')
  expect(container.querySelector('.step-running').textContent).toContain('Lock the PC')
  await render(<ScheduledActionCard timer={{ ...waiting(), status: 'cancelled' }} />)
  expect(container.querySelector('.schedule-status').textContent).toContain('Cancelled')
  expect(container.querySelectorAll('.step-skipped')).toHaveLength(5)
})

test('a card restored from history asks the server for the outcome', async () => {
  api.getTimer.mockResolvedValue({ timer: { id: 'old', status: 'completed', steps: [{ label: 'Play Spotify', state: 'done' }] } })
  await render(<ChatTimerCard timerId="old" fallback={{ id: 'old', steps: ['Play Spotify'] }} lookup={{}} />)
  expect(api.getTimer).toHaveBeenCalledWith('old')
  expect(container.querySelector('.schedule-status').textContent).toContain('Done')
})

test('live state wins and needs no request', async () => {
  await render(<ChatTimerCard timerId="t1" fallback={{ steps: ['x'] }} lookup={{ t1: waiting(90) }} />)
  expect(api.getTimer).not.toHaveBeenCalled()
  expect(container.querySelector('.schedule-countdown').textContent).toBe('1:30')
})

test('helpers read every stored timer format', () => {
  expect(stepsOf({ action: 'shutdown', command_data: null })[0].label).toBe('Shut down the PC')
  expect(stepsOf({ command_data: { type: 'sequence', params: { commands: [{ type: 'fan_control', params: { target: 'off' } }] } } })[0].label).toBe('Turn the fan off')
  expect(statusOf({ status: 'failed', error_message: 'Expired during downtime' })).toBe('missed')
  expect(formatCountdown(3725)).toBe('1:02:05')
})
