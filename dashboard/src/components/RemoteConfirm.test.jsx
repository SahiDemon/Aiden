import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import RemoteConfirm, { ARM_DELAY_MS } from './RemoteConfirm'
import api from '../lib/api'
import { getPasskey } from '../lib/passkey'

jest.mock('../lib/api', () => ({ __esModule: true, default: { decideConfirmation: jest.fn(), getPasskeyStatus: jest.fn(), confirmationChallenge: jest.fn() } }))
jest.mock('../lib/passkey', () => ({ getPasskey: jest.fn(), passkeysSupported: () => true }))
jest.mock('react-hot-toast', () => ({ toast: { error: jest.fn() } }))
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let container, root
const item = () => ({ id: 'abc', summary: 'shutdown the PC', summaries: ['shutdown the PC'], expiresAt: Date.now() + 60000 })
const button = name => [...container.querySelectorAll('button')].find(node => node.textContent === name)
const render = async (confirmations, onDone = jest.fn()) => { await act(async () => root.render(<RemoteConfirm confirmations={confirmations} onDone={onDone} />)); return onDone }

beforeEach(() => {
  jest.useFakeTimers()
  api.decideConfirmation.mockReset().mockResolvedValue({ success: true })
  api.getPasskeyStatus.mockReset().mockResolvedValue({ local: true })
  api.confirmationChallenge.mockReset().mockResolvedValue({ options: { challenge: 'x' } })
  getPasskey.mockReset().mockResolvedValue({ id: 'cred' })
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container)
})
afterEach(() => { act(() => root.unmount()); container.remove(); jest.useRealTimers() })

test('shows exactly what will run, and nothing when empty', async () => {
  await render([])
  expect(container.innerHTML).toBe('')
  await render([item()])
  expect(container.textContent).toContain('Aiden wants to shutdown the PC')
})

test('Confirm is inert until armed, then approves once', async () => {
  const onDone = await render([item()])
  expect(button('Confirm').disabled).toBe(true)
  await act(async () => { button('Confirm').click() })
  expect(api.decideConfirmation).not.toHaveBeenCalled()
  act(() => { jest.advanceTimersByTime(ARM_DELAY_MS + 50) })
  expect(button('Confirm').disabled).toBe(false)
  await act(async () => { button('Confirm').click() })
  expect(api.decideConfirmation).toHaveBeenCalledWith('abc', true)
  expect(onDone).toHaveBeenCalledWith('abc')
})

test('Cancel works immediately and sends a denial', async () => {
  await render([item()])
  await act(async () => { button('Cancel').click() })
  expect(api.decideConfirmation).toHaveBeenCalledWith('abc', false)
})

test('on a remote device with a passkey, approving means verifying with the passkey', async () => {
  api.getPasskeyStatus.mockResolvedValue({ local: false, grant_seconds_left: 0 })
  await render([{ ...item(), requires_passkey: true }])
  expect(button('Confirm')).toBeUndefined()
  act(() => { jest.advanceTimersByTime(ARM_DELAY_MS + 50) })
  await act(async () => { button('Verify with fingerprint or face').click() })
  expect(api.confirmationChallenge).toHaveBeenCalledWith('abc')
  expect(getPasskey).toHaveBeenCalledWith({ challenge: 'x' })
  expect(api.decideConfirmation).toHaveBeenCalledWith('abc', true, { id: 'cred' })
})

test('a cancelled passkey prompt keeps the request open to try again', async () => {
  api.getPasskeyStatus.mockResolvedValue({ local: false })
  getPasskey.mockRejectedValue(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
  const onDone = await render([{ ...item(), requires_passkey: true }])
  act(() => { jest.advanceTimersByTime(ARM_DELAY_MS + 50) })
  await act(async () => { button('Verify with fingerprint or face').click() })
  expect(api.decideConfirmation).not.toHaveBeenCalled()
  expect(onDone).not.toHaveBeenCalled()
})
