(() => {
  let apiBase = 'http://127.0.0.1:5000'
  let wsUrl = 'ws://127.0.0.1:5000/api/v1/ws'

  const stageEl = document.getElementById('splash-stage')
  const statusEl = document.getElementById('splash-status')
  const canvas = document.getElementById('splash-canvas')
  const actionsEl = document.getElementById('splash-actions')
  const errorTextEl = document.getElementById('splash-error-text')
  const openNowBtn = document.getElementById('btn-open-now')
  const retryBtn = document.getElementById('btn-retry')

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches

  let currentMode = 'booting' // booting | speaking | ready | error | exiting
  let handoffStarted = false
  let ws = null
  let pollTimer = null
  let speakingCapTimer = null
  let rafId = null
  let seenSpeaking = false

  // Theme colours (read from the CSS tokens; re-read when the theme changes).
  const palette = { accent: '#61a4ff', hi: '#a6edff', accent2: '#4cd9ff', ember: false }
  function readPalette() {
    const css = getComputedStyle(document.documentElement)
    const pick = (name, fallback) => css.getPropertyValue(name).trim() || fallback
    palette.accent = pick('--accent', palette.accent)
    palette.hi = pick('--accent-hi', palette.hi)
    palette.accent2 = pick('--accent-2', palette.accent2)
    palette.ember = document.documentElement.getAttribute('data-theme') === 'phoenix'
  }
  readPalette()
  if (window.AidenTheme) window.AidenTheme.onChange(readPalette)

  function invoke(command, args = {}) {
    const internals = window.__TAURI_INTERNALS__
    if (internals && typeof internals.invoke === 'function') {
      return internals.invoke(command, args)
    }
    const core = window.__TAURI__?.core
    if (core && typeof core.invoke === 'function') {
      return core.invoke(command, args)
    }
    return Promise.resolve(null)
  }

  function playEntranceBloomSound() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext
      if (!AudioCtx) return
      const ctx = new AudioCtx()
      const now = ctx.currentTime + 0.03

      const filter = ctx.createBiquadFilter()
      filter.type = 'lowpass'
      filter.frequency.setValueAtTime(680, now)
      filter.frequency.exponentialRampToValueAtTime(2400, now + 0.32)
      filter.frequency.exponentialRampToValueAtTime(920, now + 0.72)

      const master = ctx.createGain()
      master.gain.setValueAtTime(0.0001, now)
      master.gain.linearRampToValueAtTime(0.065, now + 0.14)
      master.gain.exponentialRampToValueAtTime(0.0001, now + 0.78)

      filter.connect(master)
      master.connect(ctx.destination)

      // Soft warm D-major-9 studio bloom chord (D4, A4, E5, F#5)
      const freqs = [293.66, 440.0, 659.25, 739.99]
      freqs.forEach((freq, idx) => {
        const osc = ctx.createOscillator()
        const voiceGain = ctx.createGain()
        osc.type = idx === 0 ? 'triangle' : 'sine'
        osc.frequency.setValueAtTime(freq * 0.985, now + idx * 0.035)
        osc.frequency.exponentialRampToValueAtTime(freq, now + idx * 0.035 + 0.18)
        voiceGain.gain.setValueAtTime(idx < 2 ? 0.34 : 0.16, now)
        osc.connect(voiceGain)
        voiceGain.connect(filter)
        osc.start(now + idx * 0.035)
        osc.stop(now + 0.82)
      })

      setTimeout(() => {
        ctx.close().catch(() => {})
      }, 950)
    } catch {
      // Autoplay or audio device unavailable — skip silently.
    }
  }

  function setMode(mode, label) {
    currentMode = mode
    stageEl.setAttribute('data-state', mode)
    if (label) statusEl.textContent = label
  }

  function startSilkWaveCanvas() {
    const ctx = canvas?.getContext('2d')
    if (!ctx) return

    let width = 0
    let height = 0
    let phase = 0
    let amplitude = 2
    let lastTime = performance.now()
    const bornAt = lastTime

    // Subtle floating gold dust particles
    const motes = Array.from({ length: 16 }, (_, idx) => ({
      x: (idx + 0.5) / 16,
      y: 0.32 + ((idx * 37) % 36) / 100,
      r: 0.9 + (idx % 3) * 0.55,
      speed: 0.015 + (idx % 5) * 0.006,
      phase: idx * 1.1,
    }))

    const resize = () => {
      const rect = canvas.getBoundingClientRect()
      width = rect.width || 560
      height = rect.height || 320
      const ratio = Math.min(window.devicePixelRatio || 1, 2)
      canvas.width = Math.round(width * ratio)
      canvas.height = Math.round(height * ratio)
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    }

    const draw = (now) => {
      const dt = Math.min(now - lastTime, 64) / 1000
      lastTime = now
      const age = (now - bornAt) / 1000
      const introFactor = Math.min(1, age / 0.65)

      let targetAmp = 22
      let speed = 1.05
      if (currentMode === 'speaking') {
        targetAmp = 54
        speed = 2.65
      } else if (currentMode === 'ready') {
        targetAmp = 14
        speed = 0.85
      } else if (currentMode === 'exiting') {
        targetAmp = 1.5
        speed = 0.4
      } else if (currentMode === 'error') {
        targetAmp = 6
        speed = 0.3
      }

      amplitude += (targetAmp * introFactor - amplitude) * 0.085
      phase += dt * speed

      ctx.clearRect(0, 0, width, height)

      const centerY = height * 0.43

      // 7-strand signature Aiden silk wave ribbons
      for (let line = 0; line < 7; line += 1) {
        ctx.beginPath()
        for (let x = 0; x <= width; x += 3) {
          const normX = x / width
          const envelope = Math.pow(Math.sin(Math.PI * normX), 2.0)
          const wave1 = Math.sin(normX * 11.5 + phase + line * 0.34)
          const wave2 = 0.42 * Math.sin(normX * 20.0 - phase * 0.75 + line * 0.24)
          const y = centerY + envelope * amplitude * (wave1 + wave2)
          if (x === 0) ctx.moveTo(x, y)
          else ctx.lineTo(x, y)
        }
        const alpha = (currentMode === 'speaking' ? 0.78 : 0.56) - line * 0.068
        ctx.strokeStyle = line === 0 ? palette.hi : palette.accent
        ctx.globalAlpha = Math.max(0.06, alpha * introFactor)
        ctx.lineWidth = line === 0 ? 1.85 : 1.05
        ctx.stroke()
      }

      // Floating warm gold dust motes
      for (const m of motes) {
        const mx = ((m.x + age * m.speed) % 1) * width
        // Phoenix dust rises like embers; Blue drifts sideways as before.
        const rise = palette.ember && !reducedMotion ? ((m.phase * 0.37 + age * (0.05 + m.speed * 2.2)) % 1) : 0
        const my = palette.ember && !reducedMotion
          ? height * (0.72 - rise * 0.5) + Math.sin(age * 1.7 + m.phase) * 6
          : m.y * height + Math.sin(age * 1.7 + m.phase) * 9
        const edgeFade = Math.sin(Math.PI * (mx / width))
        ctx.beginPath()
        ctx.arc(mx, my, m.r, 0, Math.PI * 2)
        ctx.fillStyle = palette.ember && m.phase % 2 > 1 ? palette.accent2 : palette.hi
        const lifeFade = palette.ember && !reducedMotion ? Math.sin(Math.PI * rise) : 1
        ctx.globalAlpha = Math.max(0, edgeFade * lifeFade * (currentMode === 'speaking' ? 0.5 : 0.28) * introFactor)
        ctx.fill()
      }

      ctx.globalAlpha = 1
      if (!reducedMotion) {
        rafId = requestAnimationFrame(draw)
      }
    }

    resize()
    window.addEventListener('resize', resize)
    rafId = requestAnimationFrame(draw)
  }

  function cleanup() {
    if (pollTimer) {
      clearInterval(pollTimer)
      pollTimer = null
    }
    if (speakingCapTimer) {
      clearTimeout(speakingCapTimer)
      speakingCapTimer = null
    }
    if (ws) {
      try {
        ws.onclose = null
        ws.onerror = null
        ws.close()
      } catch {
        // ignore
      }
      ws = null
    }
  }

  function finishSplash({ setupRequired = false, delayMs = 340 } = {}) {
    if (handoffStarted) return
    handoffStarted = true
    cleanup()
    setMode('ready', setupRequired ? 'Setup' : 'Ready')

    setTimeout(() => {
      setMode('exiting', '')
      setTimeout(() => {
        if (rafId) cancelAnimationFrame(rafId)
        void invoke('desktop_finish_splash', { setupRequired })
      }, reducedMotion ? 20 : 360)
    }, reducedMotion ? 40 : delayMs)
  }

  let splashHidden = false

  function handleGreetingEvent(greeting) {
    if (!greeting || handoffStarted) return
    const state = greeting.state

    if (state === 'speaking') {
      seenSpeaking = true
      actionsEl.hidden = true
      if (!splashHidden) {
        // The startup entrance takes over now (it plays with the startup music and the greeting):
        // fade the splash out so the two never overlap. The main window still opens when the greeting is done.
        splashHidden = true
        setMode('exiting', '')
        setTimeout(() => void invoke('desktop_hide_splash'), reducedMotion ? 20 : 420)
      }
      if (!speakingCapTimer) {
        speakingCapTimer = setTimeout(() => {
          finishSplash({ setupRequired: false, delayMs: 180 })
        }, 45000)
      }
    } else if (state === 'done') {
      finishSplash({ setupRequired: false, delayMs: seenSpeaking ? 260 : 420 })
    }
  }

  function applySnapshot(snapshot) {
    if (!snapshot || handoffStarted) return

    if (snapshot.setup_required || snapshot.stage === 'setup_required') {
      finishSplash({ setupRequired: true, delayMs: 520 })
      return
    }

    if (snapshot.stage === 'error') {
      setMode('error', 'Startup issue')
      errorTextEl.textContent = snapshot.error || 'Could not start Aiden services.'
      actionsEl.hidden = false
      return
    }

    if (snapshot.greeting && snapshot.greeting.state && snapshot.greeting.state !== 'idle') {
      handleGreetingEvent(snapshot.greeting)
      return
    }

    if (snapshot.stage === 'wake_word') {
      statusEl.textContent = 'Warming up'
    } else if (snapshot.stage === 'services') {
      statusEl.textContent = 'Connecting'
    } else if (snapshot.ready) {
      finishSplash({ setupRequired: false, delayMs: 320 })
    }
  }

  function connectWebSocket() {
    if (handoffStarted || ws) return
    try {
      const socket = new WebSocket(wsUrl)
      ws = socket
      socket.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data)
          if (msg.type === 'startup_status' || msg.type === 'startup_stage') {
            applySnapshot(msg.data)
          } else if (msg.type === 'startup_greeting') {
            handleGreetingEvent(msg.data)
          } else if (msg.type === 'ping') {
            socket.send(JSON.stringify({ type: 'pong' }))
          }
        } catch {
          // ignore malformed messages
        }
      }
      socket.onclose = () => {
        if (ws === socket) ws = null
      }
      socket.onerror = () => {
        if (ws === socket) ws = null
      }
    } catch {
      ws = null
    }
  }

  async function pollStartupStatus() {
    if (handoffStarted) return
    try {
      const res = await fetch(`${apiBase}/api/v1/startup/status`, { cache: 'no-store' })
      if (!res.ok) return
      const snapshot = await res.json()
      applySnapshot(snapshot)
      if (!ws && !handoffStarted) {
        connectWebSocket()
      }
    } catch {
      // Backend still warming up — keep polling silently.
    }
  }

  async function refreshBackendOrigin() {
    try {
      const origin = await invoke('desktop_get_backend_origin')
      if (origin && origin.http_origin && origin.ws_origin) {
        apiBase = origin.http_origin.replace(/\/$/, '')
        wsUrl = `${origin.ws_origin.replace(/\/$/, '')}/api/v1/ws`
      }
    } catch {
      // Fall back to default local port 5000.
    }
  }

  openNowBtn.addEventListener('click', () => {
    finishSplash({ setupRequired: false, delayMs: 40 })
  })

  retryBtn.addEventListener('click', async () => {
    actionsEl.hidden = true
    setMode('booting', 'Restarting')
    if (ws) {
      try {
        ws.onclose = null
        ws.onerror = null
        ws.close()
      } catch {
        // ignore
      }
      ws = null
    }
    try {
      await invoke('desktop_restart_backend')
      await refreshBackendOrigin()
      void pollStartupStatus()
    } catch (err) {
      setMode('error', 'Startup issue')
      errorTextEl.textContent = String(err || 'Could not restart Aiden backend.')
      actionsEl.hidden = false
    }
  })

  async function bootstrap() {
    startSilkWaveCanvas()

    try {
      const settings = await invoke('desktop_get_settings')
      if (!settings || settings.start_sound_enabled !== false) {
        playEntranceBloomSound()
      }
    } catch {
      playEntranceBloomSound()
    }

    await refreshBackendOrigin()
    void pollStartupStatus()
    pollTimer = setInterval(pollStartupStatus, 260)

    setTimeout(() => {
      if (!handoffStarted && currentMode === 'booting') {
        errorTextEl.textContent = 'Engine is taking longer than expected.'
        actionsEl.hidden = false
      }
    }, 45000)
  }

  void bootstrap()
})()
