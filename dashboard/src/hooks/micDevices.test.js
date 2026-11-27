import { chooseDevice, classifyMic, isVirtualMic, loadSavedMic, normalizeDevices, saveMic } from './micDevices'

const input = (deviceId, label, groupId = deviceId) => ({ kind: 'audioinput', deviceId, label, groupId })
const STEAM_BOX = [
  input('default', 'Default - Microphone (Steam Streaming Microphone)', 'steam'),
  input('communications', 'Communications - Microphone (Steam Streaming Microphone)', 'steam'),
  input('steam1', 'Microphone (Steam Streaming Microphone)', 'steam'),
  input('rt1', 'Microphone (Realtek High Definition Audio)', 'rt'),
  input('cam1', 'Webcam Microphone (C920)', 'cam'),
  { kind: 'audiooutput', deviceId: 'out1', label: 'Speakers' },
]

afterEach(() => window.localStorage.clear())

test('classifies virtual, soft-virtual and real devices by label', () => {
  ;['Microphone (Steam Streaming Microphone)', 'CABLE Output (VB-Audio Virtual Cable)', 'Voicemeeter Out B1', 'Stereo Mix (Realtek)', 'OBS Virtual Camera audio', 'Oculus Virtual Audio Device', 'What U Hear', 'Loopback Audio']
    .forEach(label => expect(isVirtualMic(label)).toBe(true))
  expect(classifyMic('Elgato Wave Link Stream')).toBe('soft')
  ;['Microphone (Realtek High Definition Audio)', 'NVIDIA Broadcast', 'Krisp Microphone', 'Robson USB Mic', '']
    .forEach(label => expect(classifyMic(label)).toBe('real'))
})

test('default and communications collapse into one System default entry and real duplicates vanish', () => {
  const { devices, hasLabels } = normalizeDevices(STEAM_BOX)
  expect(hasLabels).toBe(true)
  expect(devices.map(d => d.label)).toEqual([
    'System default (Microphone (Steam Streaming Microphone))',
    'Microphone (Realtek High Definition Audio)',
    'Webcam Microphone (C920)',
  ])
  expect(devices[0].virtual).toBe(true)
})

test('empty labels collapse to a single Default microphone entry', () => {
  const { devices, hasLabels } = normalizeDevices([{ kind: 'audioinput', deviceId: '', label: '' }])
  expect(hasLabels).toBe(false)
  expect(devices).toHaveLength(1)
  expect(devices[0]).toMatchObject({ deviceId: '', label: 'Default microphone' })
})

test('a virtual system default is skipped for the best real microphone, with a note', () => {
  const { devices } = normalizeDevices(STEAM_BOX)
  const choice = chooseDevice(devices, null)
  expect(choice.deviceId).toBe('rt1')
  expect(choice.source).toBe('auto')
  expect(choice.note).toBe("Windows' default input is a virtual device (Microphone (Steam Streaming Microphone)), so Aiden picked Microphone (Realtek High Definition Audio).")
})

test('a real system default is kept as is', () => {
  const { devices } = normalizeDevices([input('default', 'Default - Microphone (Realtek)'), input('r1', 'Microphone (Realtek)')])
  expect(chooseDevice(devices, null)).toMatchObject({ deviceId: 'default', source: 'default', note: '' })
})

test('Wave Link is only auto-picked when no real input exists', () => {
  const withReal = normalizeDevices([input('default', 'Default - Voicemeeter Out B1'), input('w', 'Elgato Wave Link'), input('r', 'USB Microphone')]).devices
  expect(chooseDevice(withReal, null).deviceId).toBe('r')
  const without = normalizeDevices([input('default', 'Default - Voicemeeter Out B1'), input('w', 'Elgato Wave Link')]).devices
  expect(chooseDevice(without, null).deviceId).toBe('w')
})

test('when every device is virtual the default stays and the note says so', () => {
  const { devices } = normalizeDevices([input('default', 'Default - Voicemeeter Out B1'), input('v', 'CABLE Output (VB-Audio Virtual Cable)')])
  const choice = chooseDevice(devices, null)
  expect(choice).toMatchObject({ deviceId: 'default', allVirtual: true })
  expect(choice.note).toContain('virtual')
})

test('a saved device wins, even a virtual one, and a missing one falls back with a note', () => {
  const { devices } = normalizeDevices(STEAM_BOX)
  expect(chooseDevice(devices, { deviceId: 'cam1', label: 'Webcam Microphone (C920)' })).toMatchObject({ deviceId: 'cam1', source: 'saved', note: '' })
  const gone = chooseDevice(devices, { deviceId: 'old', label: 'USB Mic' })
  expect(gone).toMatchObject({ deviceId: 'rt1', source: 'missing' })
  expect(gone.note).toContain('USB Mic')
})

test('before permission a saved id is trusted because the list cannot be checked', () => {
  const { devices, hasLabels } = normalizeDevices([{ kind: 'audioinput', deviceId: '', label: '' }])
  expect(chooseDevice(devices, { deviceId: 'abc', label: 'Headset' }, hasLabels)).toMatchObject({ deviceId: 'abc', source: 'saved' })
})

test('the saved choice round-trips through localStorage and survives broken storage', () => {
  expect(loadSavedMic()).toBeNull()
  saveMic({ deviceId: 'abc', label: 'Headset' })
  expect(loadSavedMic()).toEqual({ deviceId: 'abc', label: 'Headset' })
  saveMic(null)
  expect(loadSavedMic()).toBeNull()
  window.localStorage.setItem('aiden.live.mic', '{bad json')
  expect(loadSavedMic()).toBeNull()
  const spy = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full') })
  expect(() => saveMic({ deviceId: 'x', label: '' })).not.toThrow()
  spy.mockRestore()
})
