import {
  backendHttpOrigin,
  ensureBackendOrigin,
  isBackendOriginReady,
  isDesktopApp,
} from './desktop'

const getApiBase = () => `${backendHttpOrigin()}/api/v1`

class ApiClient {
  get baseUrl() {
    return getApiBase()
  }

  async request(endpoint, options = {}) {
    if (isDesktopApp() && !isBackendOriginReady()) {
      await ensureBackendOrigin()
    }
    const url = `${this.baseUrl}${endpoint}`
    const config = {
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
      },
      ...options,
    }

    try {
      const response = await fetch(url, config)
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || data.message || 'Request failed')
      }

      return data
    } catch (error) {
      console.error(`API Error [${endpoint}]:`, error)
      throw error
    }
  }

  async getLiveStatus() {
    return this.request('/live/status')
  }

  // Speech options and voice preview (settings -> Speech)
  async getSpeechOptions() {
    return this.request('/speech/options')
  }

  // Resolves to an audio Blob played in the browser; errors carry the server's JSON message.
  async previewSpeech(body, { signal } = {}) {
    if (isDesktopApp() && !isBackendOriginReady()) {
      await ensureBackendOrigin()
    }
    const response = await fetch(`${this.baseUrl}/speech/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    })
    if (!response.ok) {
      let message = 'Preview failed'
      try {
        const data = await response.json()
        message = data.detail || data.message || message
      } catch (error) {
        // non-JSON error body: keep the generic message
      }
      throw new Error(message)
    }
    return response.blob()
  }

  async getSettings() {
    return this.request('/settings')
  }

  async updateSettings(data) {
    return this.request('/settings', {
      method: 'PUT',
      body: JSON.stringify({ settings: data }),
    })
  }

  async getProviderModels(provider) {
    return this.request(`/settings/providers/models?provider=${encodeURIComponent(provider)}`)
  }

  async sendMessage(message, isVoice = false, clientMessageId) {
    // Desktop Voice Studio runs on the PC itself, so route spoken replies through the single local TTS engine.
    const source = isVoice && isDesktopApp() ? 'local' : 'web'
    return this.request('/conversation/message', {
      method: 'POST',
      body: JSON.stringify({ message, input_type: isVoice ? 'voice' : 'text', source, client_message_id: clientMessageId }),
    })
  }

  async newConversation() {
    return this.request('/conversation/new', { method: 'POST' })
  }

  async resumeConversation(id) {
    return this.request(`/conversations/${encodeURIComponent(id)}/resume`, { method: 'POST' })
  }

  async getConversations() {
    return this.request('/conversations')
  }

  async getConversation(id) {
    return this.request(`/conversations/${id}`)
  }

  async deleteConversation(id) {
    return this.request(`/conversations/${id}`, {
      method: 'DELETE',
    })
  }

  async getConversationHistory(limit = 50) {
    return this.request(`/conversation/history?limit=${limit}`)
  }

  async getDevices() {
    return this.request('/esp32/devices')
  }

  async getESP32Device() {
    return this.request('/esp32/device')
  }

  async controlDevice(deviceId, command) {
    return this.request('/esp32/control', {
      method: 'POST',
      body: JSON.stringify({ device_id: deviceId, command }),
    })
  }

  async controlESP32(payload) {
    return this.request('/esp32/control', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  }

  async getSystemStatus() {
    return this.request('/system/status')
  }

  async getHealth() {
    return this.request('/health')
  }

  // Dangerous commands from remote devices wait here until Confirm is pressed
  async decideConfirmation(id, approved, credential) {
    return this.request(`/confirmations/${encodeURIComponent(id)}`, { method: 'POST', body: JSON.stringify({ approved, ...(credential ? { credential } : {}) }) })
  }

  async confirmationChallenge(id) {
    return this.request(`/confirmations/${encodeURIComponent(id)}/challenge`, { method: 'POST' })
  }

  // Phone passkey: set up from the PC (pairing code), then approve with fingerprint/face
  async getPasskeyStatus() {
    return this.request('/passkeys/status')
  }

  async createPairingCode() {
    return this.request('/passkeys/pairing-code', { method: 'POST' })
  }

  async passkeyRegisterBegin(code) {
    return this.request('/passkeys/register/begin', { method: 'POST', body: JSON.stringify({ code }) })
  }

  async passkeyRegisterFinish(session, credential, name) {
    return this.request('/passkeys/register/finish', { method: 'POST', body: JSON.stringify({ session, credential, name }) })
  }

  async removePasskey(id) {
    return this.request(`/passkeys/${encodeURIComponent(id)}`, { method: 'DELETE' })
  }

  async getRemoteActivity() {
    return this.request('/passkeys/activity')
  }

  async clearRemoteActivity() {
    return this.request('/passkeys/activity', { method: 'DELETE' })
  }

  async revokeApprovals() {
    return this.request('/passkeys/revoke-grants', { method: 'POST' })
  }

  async getActiveTimers() {
    return this.request('/timers')
  }

  async getTimer(id) {
    return this.request(`/timers/${encodeURIComponent(id)}`)
  }

  async cancelTimer(id) {
    return this.request(`/timers/${id}`, {
      method: 'DELETE',
    })
  }

  async activateVoice() {
    return this.request('/voice/activate', {
      method: 'POST',
    })
  }

  // Game Booster & App Manager
  async getBoosterStatus() {
    return this.request('/booster/status')
  }

  async getBoosterApps(includeProtected = false) {
    return this.request(`/booster/apps?include_protected=${includeProtected ? 'true' : 'false'}`)
  }

  async triggerBoost(profileId = null, appOverrides = null) {
    const body = {}
    if (profileId) body.profile_id = profileId
    if (appOverrides && Object.keys(appOverrides).length) body.app_overrides = appOverrides
    return this.request('/booster/boost', {
      method: 'POST',
      body: JSON.stringify(body),
    })
  }

  // Booster actions can wait on a UAC prompt, so they get a bounded wait instead of hanging the UI forever.
  async boosterPost(endpoint, body, timeoutMs = 120000) {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    try {
      return await this.request(endpoint, {
        method: 'POST',
        body: JSON.stringify(body || {}),
        signal: controller.signal,
      })
    } catch (error) {
      if (error?.name === 'AbortError') {
        throw new Error('Game Booster is taking too long to answer. Check for a Windows Administrator prompt, then refresh.')
      }
      throw error
    } finally {
      clearTimeout(timer)
    }
  }

  async triggerRestore(appKeys = null) {
    return this.boosterPost('/booster/restore', appKeys ? { app_keys: appKeys } : {})
  }

  async retryBoosterAsAdmin(appKeys = null) {
    return this.boosterPost('/booster/retry-admin', appKeys ? { app_keys: appKeys } : {})
  }

  async dismissBoosterApps(appKeys) {
    return this.boosterPost('/booster/dismiss', { app_keys: appKeys }, 30000)
  }

  // Frees cached memory (Mem Reduct style). May show ONE Windows Administrator prompt, so allow a long wait.
  async cleanBoosterMemory() {
    return this.boosterPost('/booster/clean-memory', {})
  }

  async resetBoosterProfile(profileId) {
    return this.boosterPost(`/booster/profiles/${encodeURIComponent(profileId)}/reset`, {}, 30000)
  }

  async getBoosterProfiles() {
    return this.request('/booster/profiles')
  }

  async upsertBoosterProfile(profileId, profile) {
    return this.request(`/booster/profiles/${encodeURIComponent(profileId)}`, {
      method: 'PUT',
      body: JSON.stringify(profile),
    })
  }

  async activateBoosterProfile(profileId) {
    return this.request(`/booster/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: 'POST',
    })
  }

  async deleteBoosterProfile(profileId) {
    return this.request(`/booster/profiles/${encodeURIComponent(profileId)}`, {
      method: 'DELETE',
    })
  }

  async getWatchedGames() {
    return this.request('/booster/games')
  }

  async saveWatchedGames(games) {
    return this.request('/booster/games', {
      method: 'PUT',
      body: JSON.stringify({ games }),
    })
  }

  async scanInstalledGames() {
    return this.request('/booster/games/scan', { method: 'POST' })
  }

  async updateBoosterSettings(settings) {
    return this.request('/booster/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    })
  }

  async getBoosterServices() {
    return this.request('/booster/services')
  }

  async updateProtectedExtras(protectedExtras) {
    return this.request('/booster/protected', {
      method: 'PUT',
      body: JSON.stringify({ protected_extras: protectedExtras }),
    })
  }

  // Desktop shell & first-run setup
  async getStartupStatus() {
    return this.request('/startup/status')
  }

  async getDesktopSettings() {
    return this.request('/desktop/settings')
  }

  async updateDesktopSettings(updates) {
    return this.request('/desktop/settings', {
      method: 'PUT',
      body: JSON.stringify(updates),
    })
  }

  async getSetupStatus() {
    return this.request('/setup/status')
  }

  async saveSetupEnv(payload) {
    return this.request('/setup/env', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  }

  async downloadVoskModel() {
    return this.request('/setup/download-vosk', {
      method: 'POST',
    })
  }

  async toggleWakeWord() {
    return this.request('/system/wake-word/toggle', {
      method: 'POST',
    })
  }
}

const api = new ApiClient()
export default api
