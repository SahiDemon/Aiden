import React, { useEffect, useState } from 'react'
import { Check, Download, KeyRound, Sparkles, Volume2 } from 'lucide-react'
import { toast } from 'react-hot-toast'
import api from '../../lib/api'
import { desktopActions, isDesktopApp } from '../../lib/desktop'

const FirstRunWizard = ({ missingKeys = [], dataDir = '', voskPresent = false, onComplete }) => {
  const [step, setStep] = useState(1)
  const [saving, setSaving] = useState(false)
  const [voskReady, setVoskReady] = useState(Boolean(voskPresent))
  const [voskProgress, setVoskProgress] = useState(0)
  const [voskStatus, setVoskStatus] = useState(voskPresent ? 'done' : 'idle')
  const [stepError, setStepError] = useState('')
  const [form, setForm] = useState({
    llm_provider: 'gemini',
    gemini_api_key: '',
    groq_api_key: '',
    ollama_base_url: 'http://localhost:11434',
    neon_database_url: '',
    redis_url: '',
    user_name: 'Sir',
    tts_provider: 'edge',
    tts_voice: 'en-US-AvaNeural',
  })

  const update = (key, value) => {
    setStepError('')
    setForm((prev) => ({ ...prev, [key]: value }))
  }

  const downloadingVosk = voskStatus === 'downloading' || voskStatus === 'extracting'

  useEffect(() => {
    if (!downloadingVosk || typeof api.getSetupStatus !== 'function') return undefined
    const timer = setInterval(async () => {
      try {
        const status = await api.getSetupStatus()
        const dl = status?.vosk_download
        if (status?.vosk_present || dl?.status === 'done') {
          setVoskReady(true)
          setVoskStatus('done')
          setVoskProgress(100)
          toast.success('Offline Vosk wake-word model installed')
        } else if (dl?.status === 'error') {
          setVoskStatus('error')
          toast.error(dl.error || 'Vosk download failed')
        } else if (dl) {
          setVoskStatus(dl.status || 'downloading')
          setVoskProgress(dl.progress || 0)
        }
      } catch {
        // retry next tick
      }
    }, 1000)
    return () => clearInterval(timer)
  }, [downloadingVosk])

  const validateStepOne = () => {
    if (form.llm_provider === 'gemini' && !form.gemini_api_key.trim()) {
      return 'Please enter your Gemini API key before continuing.'
    }
    if (form.llm_provider === 'groq' && !form.groq_api_key.trim()) {
      return 'Please enter your Groq API key before continuing.'
    }
    if (form.llm_provider === 'ollama' && !form.ollama_base_url.trim()) {
      return 'Please enter your Ollama Base URL before continuing.'
    }
    if (!form.neon_database_url.trim()) {
      return 'Please enter your Neon PostgreSQL database URL.'
    }
    if (!form.redis_url.trim()) {
      return 'Please enter your Redis URL.'
    }
    return ''
  }

  const handleContinue = () => {
    const err = validateStepOne()
    if (err) {
      setStepError(err)
      toast.error(err)
      return
    }
    setStepError('')
    setStep(2)
  }

  const handleSave = async (event) => {
    event.preventDefault()
    if (downloadingVosk) {
      toast.error('Wait a few seconds for the Vosk model download to finish before launching.')
      return
    }
    const err = validateStepOne()
    if (err) {
      setStep(1)
      setStepError(err)
      toast.error(err)
      return
    }
    setSaving(true)
    try {
      await api.saveSetupEnv(form)
      toast.success('Configuration saved! Launching Aiden…')
      if (isDesktopApp()) {
        await desktopActions.restartBackend()
      }
      onComplete?.()
    } catch (error) {
      toast.error(error?.message || 'Could not save setup configuration')
    } finally {
      setSaving(false)
    }
  }

  const handleDownloadVosk = async () => {
    setVoskStatus('downloading')
    setVoskProgress(2)
    try {
      const result = await api.downloadVoskModel()
      setVoskStatus(result?.status || 'downloading')
      setVoskProgress(result?.progress || 2)
      toast.success('Downloading offline Vosk wake-word model…')
    } catch (error) {
      toast.error(error?.message || 'Could not download Vosk model')
      setVoskStatus('error')
    }
  }

  return (
    <div className="first-run-backdrop" role="dialog" aria-modal="true" aria-label="Welcome to Aiden setup">
      <form className="first-run-card" onSubmit={handleSave}>
        <div className="first-run-header">
          <div className="first-run-mark" aria-hidden="true">a</div>
          <div>
            <p className="section-kicker">FIRST-TIME SETUP</p>
            <h1>Welcome to Aiden</h1>
            <p className="first-run-sub">
              Your credentials stay strictly local on this PC ({dataDir || '%APPDATA%\\Aiden'}).
            </p>
          </div>
        </div>

        <div className="first-run-steps" aria-hidden="true">
          <span className={step === 1 ? 'active' : 'done'}>1 · AI & Services</span>
          <span className={step === 2 ? 'active' : ''}>2 · Voice & Finish</span>
        </div>

        {step === 1 ? (
          <div className="first-run-fields">
            <div className="first-run-row">
              <label>
                <span>What should Aiden call you?</span>
                <input
                  type="text"
                  value={form.user_name}
                  onChange={(e) => update('user_name', e.target.value)}
                  placeholder="Sir"
                />
              </label>
              <label>
                <span>AI Provider</span>
                <select
                  value={form.llm_provider}
                  onChange={(e) => update('llm_provider', e.target.value)}
                >
                  <option value="gemini">Google Gemini</option>
                  <option value="groq">Groq</option>
                  <option value="ollama">Ollama (Local)</option>
                </select>
              </label>
            </div>

            {form.llm_provider === 'gemini' && (
              <label>
                <span><KeyRound size={12} /> Gemini API Key *</span>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={form.gemini_api_key}
                  onChange={(e) => update('gemini_api_key', e.target.value)}
                  placeholder="AIza…"
                  required
                />
              </label>
            )}

            {form.llm_provider === 'ollama' && (
              <label>
                <span>Ollama Base URL *</span>
                <input
                  type="text"
                  value={form.ollama_base_url}
                  onChange={(e) => update('ollama_base_url', e.target.value)}
                  placeholder="http://localhost:11434"
                  required
                />
              </label>
            )}

            <label>
              <span><KeyRound size={12} /> Groq API Key {form.llm_provider === 'groq' ? '*' : '(recommended for fast Whisper STT)'}</span>
              <input
                type="password"
                autoComplete="new-password"
                value={form.groq_api_key}
                onChange={(e) => update('groq_api_key', e.target.value)}
                placeholder="gsk_…"
                required={form.llm_provider === 'groq'}
              />
            </label>

            <label>
              <span>Neon PostgreSQL Database URL *</span>
              <input
                type="password"
                autoComplete="new-password"
                value={form.neon_database_url}
                onChange={(e) => update('neon_database_url', e.target.value)}
                placeholder="postgresql://user:pass@host/dbname?sslmode=require"
                required
              />
            </label>

            <label>
              <span>Redis URL *</span>
              <input
                type="password"
                autoComplete="new-password"
                value={form.redis_url}
                onChange={(e) => update('redis_url', e.target.value)}
                placeholder="rediss://default:pass@host:port"
                required
              />
            </label>

            {stepError ? (
              <p className="first-run-hint" role="alert">{stepError}</p>
            ) : missingKeys.length > 0 ? (
              <p className="first-run-hint">Missing required keys: {missingKeys.join(', ')}</p>
            ) : null}
          </div>
        ) : (
          <div className="first-run-fields">
            <div className="first-run-row">
              <label>
                <span><Volume2 size={12} /> Voice Engine</span>
                <select
                  value={form.tts_provider}
                  onChange={(e) => update('tts_provider', e.target.value)}
                >
                  <option value="edge">Microsoft Edge Neural (Free)</option>
                  <option value="gemini">Gemini Expressive TTS</option>
                  <option value="offline">Offline Windows TTS</option>
                </select>
              </label>
              <label>
                <span>Voice Name</span>
                <input
                  type="text"
                  value={form.tts_voice}
                  onChange={(e) => update('tts_voice', e.target.value)}
                  placeholder="en-US-AvaNeural"
                />
              </label>
            </div>

            <div className="first-run-vosk">
              <div>
                <strong>Offline Wake-Word Model (Optional)</strong>
                <p>
                  {voskReady
                    ? 'Vosk offline model is installed and ready.'
                    : 'Download the lightweight ~40 MB Vosk model for offline "Aiden" wake-word detection.'}
                </p>
              </div>
              {!voskReady && (
                <button
                  type="button"
                  className="first-run-secondary"
                  onClick={handleDownloadVosk}
                  disabled={downloadingVosk}
                >
                  <Download size={14} />
                  {downloadingVosk
                    ? `${voskStatus === 'extracting' ? 'Extracting' : 'Downloading'} ${voskProgress}%`
                    : 'Download'}
                </button>
              )}
            </div>
          </div>
        )}

        <div className="first-run-actions">
          {step === 2 ? (
            <button type="button" className="first-run-secondary" onClick={() => setStep(1)} disabled={saving}>
              Back
            </button>
          ) : (
            <span className="first-run-note"><Sparkles size={13} /> Saved privately to your local .env</span>
          )}

          {step === 1 ? (
            <button type="button" className="first-run-primary" onClick={handleContinue}>
              Continue
            </button>
          ) : (
            <button type="submit" className="first-run-primary" disabled={saving || downloadingVosk}>
              <Check size={15} />
              {saving ? 'Saving…' : downloadingVosk ? 'Finishing download…' : 'Save & Launch Aiden'}
            </button>
          )}
        </div>
      </form>
    </div>
  )
}

export default FirstRunWizard
