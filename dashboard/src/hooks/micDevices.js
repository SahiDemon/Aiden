/**
 * Microphone helpers for Aiden Live: device listing, virtual-device detection, the smart default,
 * the saved choice, and a getUserMedia wrapper that survives a stale device id.
 */

// Labels (matched case-insensitively) of inputs that exist but carry no voice: virtual cables,
// loopback/"what you hear" captures, streaming mics. Edit this list to tune the smart default.
export const VIRTUAL_MIC_PATTERNS = [
  /steam streaming/i,
  /virtual/i,
  /voicemeeter/i,
  /vb-?audio/i,
  /cable (input|output)/i,
  /vb-?cable/i,
  /oculus virtual/i,
  /\bobs\b/i,
  /stereo mix/i,
  /loopback/i,
  /what u hear/i,
]
// Usable, but only auto-picked when no real microphone exists (e.g. Elgato Wave Link).
export const SOFT_VIRTUAL_MIC_PATTERNS = [/wave link/i]

export const SAVED_MIC_KEY = 'aiden.live.mic'

/** 'virtual' | 'soft' | 'real'. An empty label (permission not granted yet) is 'real'. */
export function classifyMic(label) {
  const text = String(label || '')
  if (VIRTUAL_MIC_PATTERNS.some(re => re.test(text))) return 'virtual'
  if (SOFT_VIRTUAL_MIC_PATTERNS.some(re => re.test(text))) return 'soft'
  return 'real'
}
export const isVirtualMic = label => classifyMic(label) === 'virtual'

const stripAlias = label => String(label || '').replace(/^(default|communications)\s*-\s*/i, '').trim()

/**
 * Turns the raw enumerateDevices() list into picker entries. Chromium's 'default' and
 * 'communications' pseudo-devices collapse into one "System default (<real name>)" entry first.
 * Deviceid '' means "let the browser choose".
 */
export function normalizeDevices(raw) {
  const inputs = (raw || []).filter(d => d && d.kind === 'audioinput')
  const hasLabels = inputs.some(d => d.label)
  const entry = (deviceId, label, name, isDefault = false) => {
    const tier = classifyMic(name)
    return { deviceId, label, name, tier, virtual: tier === 'virtual', isDefault }
  }
  if (!hasLabels) return { hasLabels: false, devices: [entry('', 'Default microphone', '', true)] }

  const alias = inputs.find(d => d.deviceId === 'default')
  const defName = alias ? stripAlias(alias.label) : ''
  const devices = [alias
    ? entry('default', defName ? `System default (${defName})` : 'System default', defName, true)
    : entry('', 'System default', '', true)]
  let n = 0
  inputs.forEach(d => {
    if (d.deviceId === 'default' || d.deviceId === 'communications') return
    n += 1
    const name = d.label || `Microphone ${n}`
    if (defName && name === defName) return // same physical device as the system default entry
    devices.push(entry(d.deviceId, name, name))
  })
  return { hasLabels: true, devices }
}

/**
 * Picks the device Aiden should open: the saved one if still present, else the system default,
 * unless that is virtual, in which case the best real input.
 * Returns { deviceId, label, source: 'saved'|'default'|'auto'|'missing', note, allVirtual }.
 */
export function chooseDevice(devices, saved, hasLabels = true) {
  const list = devices || []
  if (saved && saved.deviceId) {
    const hit = list.find(d => d.deviceId === saved.deviceId)
    if (hit) return { deviceId: hit.deviceId, label: hit.label, source: 'saved', note: '', allVirtual: false }
    // Without permission the browser hides ids, so a saved id cannot be verified: trust it.
    if (!hasLabels) return { deviceId: saved.deviceId, label: saved.label || 'Saved microphone', source: 'saved', note: '', allVirtual: false, unlisted: true }
  }
  const def = list.find(d => d.isDefault) || list[0]
  if (!def) return { deviceId: '', label: 'Default microphone', source: 'default', note: '', allVirtual: false }
  const missing = saved && saved.deviceId ? saved : null
  let pick = def
  let allVirtual = false
  if (def.virtual) {
    const alts = list.filter(d => d !== def && !d.virtual)
    const mic = d => /\bmic/i.test(d.name || d.label)
    const best = alts.find(d => d.tier === 'real' && mic(d)) || alts.find(d => d.tier === 'real') || alts.find(d => d.tier === 'soft')
    if (best) pick = best
    else allVirtual = list.every(d => d.virtual)
  }
  let note = ''
  if (missing) note = `Your saved microphone${missing.label ? ` (${missing.label})` : ''} isn't available, so Aiden is using ${pick.label}.`
  else if (pick !== def) note = `Windows' default input is a virtual device (${def.name || def.label}), so Aiden picked ${pick.label}.`
  else if (allVirtual) note = 'Every input Aiden can see looks like a virtual device. If it stays silent, check your microphone in Windows sound settings.'
  return { deviceId: pick.deviceId, label: pick.label, source: missing ? 'missing' : pick !== def ? 'auto' : 'default', note, allVirtual }
}

export function loadSavedMic() {
  try {
    const value = JSON.parse(window.localStorage.getItem(SAVED_MIC_KEY) || 'null')
    return value && typeof value.deviceId === 'string' && value.deviceId ? { deviceId: value.deviceId, label: String(value.label || '') } : null
  } catch { return null }
}
export function saveMic(pref) {
  try {
    if (pref && pref.deviceId) window.localStorage.setItem(SAVED_MIC_KEY, JSON.stringify({ deviceId: pref.deviceId, label: pref.label || '' }))
    else window.localStorage.removeItem(SAVED_MIC_KEY)
  } catch { /* storage unavailable or full: the choice just won't persist */ }
}

export const audioConstraints = deviceId => ({
  echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1,
  ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
})

export async function listInputs() {
  const raw = await navigator.mediaDevices.enumerateDevices()
  return normalizeDevices(raw)
}

/**
 * getUserMedia for one input. If the requested id is gone (OverconstrainedError/NotFoundError)
 * and `fallback` is on, retries once with the smart default, or with no id at all.
 */
export async function openMicStream(deviceId, { fallback = true } = {}) {
  const open = id => navigator.mediaDevices.getUserMedia({ audio: audioConstraints(id) })
  try {
    return await open(deviceId || '')
  } catch (err) {
    if (!fallback || !deviceId || !['OverconstrainedError', 'NotFoundError'].includes(err?.name)) throw err
    let alt = ''
    try {
      const { devices, hasLabels } = await listInputs()
      const choice = chooseDevice(devices, null, hasLabels)
      if (choice.deviceId !== deviceId) alt = choice.deviceId
    } catch { /* fall through to the browser default */ }
    return open(alt)
  }
}

/** RMS level 0..1 (boosted so ordinary speech reaches ~0.3-0.8). */
export function measureLevel(analyser) {
  if (!analyser) return 0
  const data = new Uint8Array(analyser.fftSize)
  analyser.getByteTimeDomainData(data)
  let sum = 0
  for (let i = 0; i < data.length; i++) { const v = (data[i] - 128) / 128; sum += v * v }
  return Math.min(1, Math.sqrt(sum / data.length) * 3.2)
}
