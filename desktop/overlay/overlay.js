(() => {
  const presenceEl = document.getElementById('presence')
  const capsuleEl = document.getElementById('voice-capsule')
  const stateLabelEl = document.getElementById('state-label')
  const textEl = document.getElementById('voice-text')
  const glowCanvas = document.getElementById('glow')
  const glowFallbackEl = document.getElementById('glow-fallback')
  const stageEl = document.getElementById('startup-stage')
  const filCanvas = document.getElementById('fil')
  const query = new URLSearchParams(location.search)

  const LABELS = {
    listening: 'Listening',
    thinking: 'Thinking',
    replying: 'Speaking',
  }

  const FALLBACK_COPY = {
    listening: 'Go ahead. I’m here.',
    thinking: 'Making the connections…',
    replying: 'Here’s what I found.',
  }

  let wsUrl = 'ws://127.0.0.1:5000/api/v1/ws'
  let ws = null
  let reconnectTimer = null
  let reconnectAttempts = 0
  let hideTimer = null

  // Window / animation phase. The glow is drawn by glow.js; this file only decides when.
  //   hidden   window hidden, no rAF, no GPU use
  //   startup  cinematic entrance playing (once per Aiden launch)
  //   active   voice session on screen (summon, then breathing aura + capsule)
  //   leaving  graceful blur/opacity exit; the window is hidden only after it completes
  let phase = 'hidden'
  let summon = false // true for a fresh summon: capsule drops in after the swell
  let startupStarted = false // module flag: the entrance is attempted once per page lifetime
  let startupToken = 0
  let startupWatchdog = null
  let greetingSpeaking = false // the startup greeting (music + voice) is playing
  let greetingHold = false // the entrance finished first, so the speaking glow carries on until the greeting ends
  let entrancePending = false // the entrance has been asked for and has not finished: nothing may cut it short
  const EXIT_SAFETY_MS = 450 // extra wait if glow.js never reports the exit as finished
  const STARTUP_SHOW_RETRIES = 10 // x500 ms: the overlay window may still be creating itself

  let overlayState = 'idle' // idle | listening | thinking | replying
  let sessionActive = false
  let userInput = ''
  let currentText = ''
  let speechId = ''
  let words = []
  let activeWord = -1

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

  let glow = null
  try {
    const entrance = window.AidenEntrance ? window.AidenEntrance.create(stageEl, filCanvas) : null
    glow = window.AidenGlow.create({
      canvas: glowCanvas,
      fallback: glowFallbackEl,
      extras: entrance,
      theme: window.AidenTheme ? window.AidenTheme.current() : 'blue',
      onEnd: () => finishStartup(),
      onLeft: () => finishExit(),
    })
  } catch (err) {
    // Never let the visuals break the overlay: the capsule still works without the glow.
    console.warn('[aiden-overlay] glow disabled:', err)
    glow = null
  }
  if (glow && window.AidenTheme) window.AidenTheme.onChange((name) => glow && glow.setTheme(name))

  function computeCaptions(displayText, wordList) {
    const text = displayText || ''
    let cursor = 0
    const starts = []
    const lowerText = text.toLowerCase()
    for (const word of wordList) {
      const idx = lowerText.indexOf(String(word.text || '').toLowerCase(), cursor)
      if (idx >= 0) cursor = idx + String(word.text || '').length
      starts.push(idx)
    }
    if (starts.some((idx) => idx < 0)) {
      return wordList.map((w) => w.text)
    }
    return starts.map((idx, i) =>
      text.slice(i === 0 ? 0 : idx, starts[i + 1] ?? text.length).trim()
    )
  }

  function render() {
    // While fading out keep the last content on screen instead of flashing the idle copy.
    if (phase === 'leaving') return
    const visualState = overlayState === 'idle' ? 'thinking' : overlayState
    const displayText = visualState === 'listening' || visualState === 'thinking'
      ? userInput
      : currentText

    presenceEl.className =
      `assistant-presence state-${visualState}${phase === 'active' ? ' active' : ''}${summon ? ' summon' : ''}`
    if (glow && phase === 'active') glow.setVisual(visualState)
    capsuleEl.className = `voice-capsule state-${visualState}`
    stateLabelEl.textContent = LABELS[visualState] || 'Listening'

    const useTimedWords = visualState === 'replying' && words.length > 0
    textEl.className = displayText || useTimedWords ? 'voice-transcript' : 'voice-prompt'

    if (useTimedWords) {
      const captions = computeCaptions(displayText, words)
      const start = Math.max(0, activeWord - 5)
      const end = Math.min(words.length, Math.max(12, activeWord + 8))
      const frag = document.createDocumentFragment()
      if (start > 0) frag.appendChild(document.createTextNode('… '))
      for (let i = start; i < end; i += 1) {
        const span = document.createElement('span')
        span.className = i === activeWord
          ? 'spoken-word current'
          : i < activeWord
            ? 'spoken-word spoken'
            : 'spoken-word'
        span.textContent = `${captions[i] || words[i].text} `
        frag.appendChild(span)
      }
      if (end < words.length) frag.appendChild(document.createTextNode('…'))
      textEl.replaceChildren(frag)
    } else {
      textEl.textContent = displayText || FALLBACK_COPY[visualState] || ''
    }
  }

  function raiseOverlay() {
    if (hideTimer) {
      clearTimeout(hideTimer)
      hideTimer = null
    }
    // While the startup greeting plays the splash still owns the launch, so the overlay may not wait for it.
    return invoke('desktop_overlay_show', { startup: greetingSpeaking })
  }

  function cancelStartupPending() {
    startupToken += 1
    if (startupWatchdog) {
      clearTimeout(startupWatchdog)
      startupWatchdog = null
    }
  }

  // idle -> active: summon (or cut the startup cinematic, or reverse a running exit)
  function activate() {
    if (phase === 'active') {
      void raiseOverlay()
      return
    }
    // The greeting's own speech arrives while the entrance is still starting up. The entrance owns the
    // screen until it ends, then hands over to the speaking glow (see endEntrance / finishStartup).
    if (entrancePending) return
    cancelStartupPending()
    const previous = phase
    void raiseOverlay()
    phase = 'active'
    const result = glow ? glow.play('voice') : 'new'
    // a reversed exit keeps the capsule where it is; every other path is a fresh summon
    summon = previous !== 'leaving' || result !== 'reverse'
    presenceEl.classList.remove('leaving')
  }

  // active -> idle: fade out first, hide the window only once the fade has finished
  function beginExit() {
    if (phase !== 'active') return
    phase = 'leaving'
    summon = false
    presenceEl.classList.remove('active', 'summon')
    presenceEl.classList.add('leaving')
    if (glow) glow.leave()
    const wait = (glow ? glow.leaveMs() : 750) + EXIT_SAFETY_MS
    if (hideTimer) clearTimeout(hideTimer)
    hideTimer = setTimeout(finishExit, wait)
  }

  function finishExit() {
    if (phase !== 'leaving') return
    if (hideTimer) {
      clearTimeout(hideTimer)
      hideTimer = null
    }
    phase = 'hidden'
    if (glow) glow.stop()
    presenceEl.classList.remove('leaving')
    void invoke('desktop_overlay_hide')
  }

  function finishStartup() {
    if (startupWatchdog) {
      clearTimeout(startupWatchdog)
      startupWatchdog = null
    }
    if (phase !== 'startup') return
    phase = 'hidden'
    entrancePending = false
    if (greetingSpeaking || overlayState !== 'idle') {
      // The entrance is shorter than the music and the greeting: hand over to the speaking glow.
      if (overlayState === 'idle') {
        greetingHold = true
        changeStage('replying')
      } else {
        changeStage(overlayState)
      }
      return
    }
    void invoke('desktop_overlay_hide')
  }

  // The entrance did not play (disabled, no window, or a voice session got there first): let any voice
  // state that was waiting for it show now.
  function endEntrance() {
    entrancePending = false
    if (overlayState !== 'idle' && phase === 'hidden') activate()
  }

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

  // Startup entrance: once per Aiden launch, at the first successful backend websocket
  // connect. Reconnects (and backend restarts) never replay it.
  async function playStartup() {
    if (!glow || phase !== 'hidden') { endEntrance(); return } // a voice session is already on screen
    const token = (startupToken += 1)
    const stale = () => token !== startupToken || phase !== 'hidden'

    let settings = null
    try {
      settings = await invoke('desktop_get_settings')
    } catch {
      // keep defaults (animation on)
    }
    if (settings && (settings.show_startup_animation === false || settings.show_voice_overlay === false)) {
      endEntrance()
      return
    }

    // The startup entrance plays while Aiden is starting, so it does not wait for the splash screen.
    // (false still means the overlay is switched off or its window is missing; retry briefly.)
    // null means "not running inside Tauri" (browser preview), which is fine.
    let shown = false
    for (let i = 0; i < STARTUP_SHOW_RETRIES && !shown; i += 1) {
      if (stale()) { endEntrance(); return }
      let result = null
      try {
        result = await invoke('desktop_overlay_show', { startup: true })
      } catch {
        endEntrance()
        return
      }
      if (result === false) await sleep(500)
      else shown = true
    }
    if (!shown) { endEntrance(); return }
    if (stale()) { endEntrance(); return } // something else took the screen while the window was being raised

    phase = 'startup'
    summon = false
    glow.play('startup')
    startupWatchdog = setTimeout(() => {
      // safety net: never leave the window raised if the animation stalls
      startupWatchdog = null
      if (phase === 'startup') {
        if (glow) glow.stop()
        finishStartup()
      }
    }, glow.durations.startup + 2500)
  }

  // The entrance belongs to the startup greeting: it starts when the greeting does (the backend plays the
  // startup music and speaks at that same moment) and the speaking glow carries it until the greeting ends.
  function onGreeting(state) {
    if (state === 'speaking') {
      greetingSpeaking = true
      if (!startupStarted) {
        startupStarted = true
        entrancePending = true
        void playStartup()
      }
    } else if (state === 'done') {
      greetingSpeaking = false
      if (greetingHold) {
        greetingHold = false
        changeStage('idle')
      }
    }
  }

  function onBackendConnected() {
    // Connecting alone starts nothing; the greeting event does (see onGreeting).
  }

  function changeStage(stage) {
    overlayState = stage
    const active = stage !== 'idle'
    sessionActive = active
    if (active) {
      activate()
    } else {
      userInput = ''
      currentText = ''
      activeWord = -1
      beginExit()
    }
    render()
  }

  function handleMessage(data) {
    if (!data || typeof data !== 'object') return
    // Browser / remote phone conversations use their own UI; leave PC overlay for local voice.
    if (data.data?.source === 'web' || data.data?.source === 'web_text') return

    switch (data.type) {
      case 'voice_transcript': {
        if (overlayState === 'listening') {
          userInput = typeof data.data?.text === 'string' ? data.data.text : ''
          render()
        }
        break
      }

      case 'startup_greeting': {
        onGreeting(data.data?.state)
        break
      }

      case 'startup_status':
      case 'startup_stage': {
        // A snapshot on connect: the greeting may already be playing.
        if (data.data?.greeting?.state === 'speaking') onGreeting('speaking')
        break
      }

      case 'tts_progress': {
        const payload = data.data
        if (!payload?.speech_id || payload.speech_id !== speechId) break
        if (payload.state === 'ended' || payload.state === 'blocked') {
          if (payload.state === 'ended') speechId = ''
          changeStage('idle')
          break
        }
        const position = payload.position
        if (typeof position === 'number' && Number.isFinite(position)) {
          activeWord = words.reduce((latest, w, idx) => (position >= w.start ? idx : latest), -1)
          render()
        }
        break
      }

      case 'message': {
        const msg = data.data
        if (msg?.role === 'user') {
          userInput = msg.content || ''
          currentText = ''
          render()
        } else if (msg?.role === 'assistant') {
          currentText = msg.content || ''
          render()
        }
        break
      }

      case 'voice_activity': {
        const va = data.data || {}
        const previous = overlayState
        if (va.active === false) {
          speechId = ''
          changeStage('idle')
        } else if (va.status === 'listening') {
          userInput = ''
          currentText = ''
          words = []
          activeWord = -1
          speechId = ''
          changeStage('listening')
        } else if (va.status === 'processing') {
          changeStage('thinking')
        } else if (va.speaking || va.status === 'speaking') {
          changeStage('replying')
        } else if (va.status === 'idle') {
          if (va.active === true || (previous === 'listening' && sessionActive)) {
            changeStage('thinking')
          } else {
            changeStage('idle')
          }
        }
        break
      }

      case 'assistant_speaking': {
        currentText = data.data?.text || ''
        speechId = data.data?.speech_id || ''
        words = Array.isArray(data.data?.words) ? data.data.words : []
        activeWord = -1
        overlayState = 'replying'
        sessionActive = true
        activate()
        render()
        break
      }

      case 'ping': {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'pong' }))
        }
        break
      }

      default:
        break
    }
  }

  function closeSocket() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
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

  function connect() {
    closeSocket()
    try {
      const socket = new WebSocket(wsUrl)
      ws = socket
      socket.onopen = () => {
        reconnectAttempts = 0
        onBackendConnected()
      }
      socket.onmessage = (event) => {
        try {
          handleMessage(JSON.parse(event.data))
        } catch {
          // ignore malformed messages
        }
      }
      socket.onclose = () => {
        if (ws !== socket) return
        ws = null
        if (overlayState !== 'idle' || sessionActive) {
          speechId = ''
          words = []
          changeStage('idle')
        }
        const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), 15000)
        reconnectAttempts += 1
        reconnectTimer = setTimeout(connect, delay)
      }
      socket.onerror = () => {
        // onclose handles reconnect
      }
    } catch {
      reconnectTimer = setTimeout(connect, 2000)
    }
  }

  async function refreshOriginAndConnect() {
    try {
      const origin = await invoke('desktop_get_backend_origin')
      if (origin && origin.ws_origin) {
        wsUrl = `${origin.ws_origin.replace(/\/$/, '')}/api/v1/ws`
      }
    } catch {
      // use default
    }
    // preview-only override so the overlay can be driven by a mock server (?debug=1&ws=...)
    if (query.get('debug') === '1' && query.get('ws')) wsUrl = query.get('ws')
    connect()
  }

  window.addEventListener('aiden-desktop', (event) => {
    const detail = event?.detail
    if (detail?.type === 'backend-origin-ready') {
      if (detail.ws_origin) {
        wsUrl = `${detail.ws_origin.replace(/\/$/, '')}/api/v1/ws`
      }
      reconnectAttempts = 0
      connect()
    }
  })

  setInterval(() => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'ping' }))
    }
  }, 30000)

  if (query.get('demo') === '1') document.body.classList.add('demo')
  if (query.get('debug') === '1') {
    window.__aidenOverlay = {
      glow,
      handleMessage,
      onBackendConnected,
      get phase() { return phase },
      get startupStarted() { return startupStarted },
      get state() { return { overlayState, sessionActive, phase } },
    }
  }

  render()
  if (query.get('nows') !== '1') void refreshOriginAndConnect()
})()
