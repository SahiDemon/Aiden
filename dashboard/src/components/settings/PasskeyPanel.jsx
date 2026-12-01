import React, { useCallback, useEffect, useState } from 'react'
import { Fingerprint, ShieldCheck } from 'lucide-react'
import { toast } from 'react-hot-toast'
import api from '../../lib/api'
import { createPasskey, passkeysSupported } from '../../lib/passkey'

const minutesLeft = seconds => Math.max(1, Math.ceil(seconds / 60))

/** Phone passkey: pair from the PC with a one-time code, then approve dangerous remote commands with fingerprint or face. */
export default function PasskeyPanel() {
  const [status, setStatus] = useState(null)
  const [error, setError] = useState('')
  const [pairing, setPairing] = useState(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [activity, setActivity] = useState(null)

  const refresh = useCallback(async () => {
    try { setStatus(await api.getPasskeyStatus()); setError('') }
    catch (caught) { setError(caught.message || 'Could not load passkey status') }
  }, [])
  useEffect(() => { refresh() }, [refresh])
  useEffect(() => {
    if (status?.local) api.getRemoteActivity().then(setActivity).catch(() => setActivity(null))
  }, [status?.local])

  const run = async work => {
    setBusy(true)
    try { await work() } catch (caught) {
      toast.error(caught.name === 'NotAllowedError' ? 'The passkey prompt was cancelled' : caught.message || 'That did not work')
    } finally { setBusy(false) }
  }

  const makeCode = () => run(async () => setPairing(await api.createPairingCode()))
  const remove = id => run(async () => { await api.removePasskey(id); await refresh(); toast.success('Passkey removed') })
  const clearActivity = () => run(async () => { await api.clearRemoteActivity(); setActivity(await api.getRemoteActivity()); toast.success('Activity cleared') })
  const endWindow = () => run(async () => { await api.revokeApprovals(); await refresh(); toast.success('Approvals ended') })
  const setUp = () => run(async () => {
    const begun = await api.passkeyRegisterBegin(code.trim())
    const credential = await createPasskey(begun.options)
    await api.passkeyRegisterFinish(begun.session, credential, /iphone|ipad/i.test(navigator.userAgent) ? 'iPhone' : /android/i.test(navigator.userAgent) ? 'Android phone' : 'This device')
    setCode(''); await refresh(); toast.success('Passkey set up')
  })

  if (error) return <div role="alert" className="settings-load-error">{error}</div>
  if (!status) return <div className="flex h-full items-center justify-center text-white/55">Loading…</div>
  const wrongHost = !status.local && status.rp_id && window.location.hostname !== status.rp_id

  return (
    <section className="space-y-6 pb-24">
      <div>
        <p className="section-kicker">SECURITY</p>
        <h2 className="flex items-center gap-2 text-xl"><Fingerprint size={22} aria-hidden="true" /> Approve with your phone</h2>
        <p className="mt-2 text-sm text-white/65">When you ask Aiden for something risky from your phone (shut down, close a program, run a command), you approve it with your fingerprint or face. One approval covers risky actions for a few minutes.</p>
      </div>

      {!status.configured && <p role="alert" className="rounded-xl border border-white/10 bg-white/5 p-4 text-sm">Set <code>API_WEBAUTHN_RP_ID</code> in the PC’s <code>.env</code> to your public address (for example aiden.sahiya.lk) and restart Aiden.</p>}

      {status.configured && (
        <p className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 p-4 text-sm">
          <ShieldCheck size={18} aria-hidden="true" />
          {status.enrolled ? `${status.count} passkey${status.count === 1 ? '' : 's'} set up. Remote approvals need one.` : 'No passkey yet. Remote approvals use a simple Confirm tap until you set one up.'}
        </p>
      )}

      {status.configured && status.local && (
        <div className="space-y-3">
          <h3 className="text-base">Add your phone</h3>
          <p className="text-sm text-white/65">Make a one-time code here, then open <strong>{status.rp_id}</strong> on your phone → Settings → Security and enter it. The code works once and expires in 5 minutes.</p>
          <button type="button" className="rounded-xl border border-white/15 px-4 py-2" disabled={busy} onClick={makeCode}>Make pairing code</button>
          {pairing && <p className="text-3xl tracking-[0.3em]" aria-live="polite">{pairing.code}</p>}
          {status.credentials.length > 0 && (
            <ul className="space-y-2">
              {status.credentials.map(item => (
                <li key={item.id} className="flex items-center justify-between rounded-xl border border-white/10 p-3 text-sm">
                  <span>{item.name}<small className="ml-2 text-white/50">{item.created}</small></span>
                  <button type="button" className="text-red-300" disabled={busy} onClick={() => remove(item.id)}>Remove</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {status.configured && !status.local && (
        <div className="space-y-3">
          <h3 className="text-base">Set up this device</h3>
          {wrongHost && <p role="alert" className="text-sm text-amber-300">Open {status.rp_id} to set up a passkey. It only works on that address.</p>}
          {!passkeysSupported() && <p role="alert" className="text-sm text-amber-300">This browser can’t create passkeys. Use a recent Chrome, Safari or Edge over https.</p>}
          <label className="block text-sm">Pairing code from your PC
            <input inputMode="numeric" autoComplete="one-time-code" maxLength={8} value={code} onChange={event => setCode(event.target.value.replace(/\D/g, ''))}
              className="mt-1 block w-full rounded-xl border border-white/15 bg-white/5 px-3 py-2 text-lg tracking-widest" />
          </label>
          <button type="button" className="rounded-xl border border-white/15 px-4 py-2" disabled={busy || wrongHost || !passkeysSupported() || code.length !== 8} onClick={setUp}>Set up passkey</button>
        </div>
      )}

      {status.local && activity && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-base">Recent remote activity</h3>
            <button type="button" className="rounded-xl border border-white/15 px-3 py-1 text-sm" disabled={busy || activity.events.length === 0} onClick={clearActivity}>Clear</button>
          </div>
          <p className="text-sm text-white/65">{activity.active_approvals} approval window{activity.active_approvals === 1 ? '' : 's'} open right now. <button type="button" className="underline" disabled={busy} onClick={endWindow}>End all</button></p>
          {activity.events.length === 0 ? <p className="text-sm text-white/55">Nothing from outside this PC yet.</p> : (
            <ul className="space-y-2 text-sm">
              {activity.events.map((item, index) => (
                <li key={`${item.time}-${index}`} className="rounded-xl border border-white/10 p-3">
                  <span className="font-medium">{item.event.replace(/_/g, ' ')}</span>
                  <small className="ml-2 text-white/50">{item.time?.replace('T', ' ').slice(0, 19)}</small>
                  {(item.text || item.what || item.caller || item.path) && <div className="mt-1 break-words text-white/65">{item.text || item.what || [item.caller, item.path].filter(Boolean).join(' ')}</div>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {status.enrolled && status.grant_seconds_left > 0 && !status.local && (
        <div className="space-y-2">
          <p className="text-sm">Approved on this device for about {minutesLeft(status.grant_seconds_left)} more minute(s).</p>
          <button type="button" className="rounded-xl border border-white/15 px-4 py-2" disabled={busy} onClick={endWindow}>End approval now</button>
        </div>
      )}
    </section>
  )
}
