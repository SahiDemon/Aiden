// Browser side of WebAuthn: converts the server's base64url JSON to what the browser API wants and back.
const toBuffer = value => {
  const padded = value + '='.repeat((4 - (value.length % 4)) % 4)
  const binary = atob(padded.replace(/-/g, '+').replace(/_/g, '/'))
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  return bytes.buffer
}

const toBase64Url = buffer => {
  const bytes = new Uint8Array(buffer)
  let binary = ''
  for (let index = 0; index < bytes.length; index += 1) binary += String.fromCharCode(bytes[index])
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export const passkeysSupported = () =>
  typeof window !== 'undefined' && Boolean(window.PublicKeyCredential) && Boolean(navigator.credentials)

const common = credential => ({
  id: credential.id,
  rawId: toBase64Url(credential.rawId),
  type: credential.type,
  clientExtensionResults: credential.getClientExtensionResults ? credential.getClientExtensionResults() : {},
})

/** Ask this device to create a passkey (fingerprint, face or device PIN). */
export async function createPasskey(options) {
  const publicKey = {
    ...options,
    challenge: toBuffer(options.challenge),
    user: { ...options.user, id: toBuffer(options.user.id) },
    excludeCredentials: (options.excludeCredentials || []).map(item => ({ ...item, id: toBuffer(item.id) })),
  }
  const credential = await navigator.credentials.create({ publicKey })
  return {
    ...common(credential),
    response: {
      clientDataJSON: toBase64Url(credential.response.clientDataJSON),
      attestationObject: toBase64Url(credential.response.attestationObject),
      transports: credential.response.getTransports ? credential.response.getTransports() : [],
    },
  }
}

/** Prove it is you with the passkey already on this device. */
export async function getPasskey(options) {
  const publicKey = {
    ...options,
    challenge: toBuffer(options.challenge),
    allowCredentials: (options.allowCredentials || []).map(item => ({ ...item, id: toBuffer(item.id) })),
  }
  const credential = await navigator.credentials.get({ publicKey })
  return {
    ...common(credential),
    response: {
      clientDataJSON: toBase64Url(credential.response.clientDataJSON),
      authenticatorData: toBase64Url(credential.response.authenticatorData),
      signature: toBase64Url(credential.response.signature),
      userHandle: credential.response.userHandle ? toBase64Url(credential.response.userHandle) : null,
    },
  }
}
