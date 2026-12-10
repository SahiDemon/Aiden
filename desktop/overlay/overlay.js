(() => {
  const presenceEl = document.getElementById('presence')
  const capsuleEl = document.getElementById('voice-capsule')
  const stateLabelEl = document.getElementById('state-label')
  const textEl = document.getElementById('voice-text')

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
    const active = overlayState !== 'idle' || sessionActive
    const visualState = overlayState === 'idle' ? 'thinking' : overlayState
    const displayText = visualState === 'listening' || visualState === 'thinking'
      ? userInput
      : currentText

    presenceEl.className = `assistant-presence state-${visualState}${active ? ' active' : ''}`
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
    void invoke('desktop_overlay_show')
  }

  function scheduleHide() {
    if (hideTimer) clearTimeout(hideTimer)
    hideTimer = setTimeout(() => {
      hideTimer = null
      if (overlayState === 'idle' && !sessionActive) {
        void invoke('desktop_overlay_hide')
      }
    }, 520)
  }

  function changeStage(stage) {
    overlayState = stage
    const active = stage !== 'idle'
    sessionActive = active
    if (active) {
      raiseOverlay()
    } else {
      userInput = ''
      currentText = ''
      activeWord = -1
      scheduleHide()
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
        raiseOverlay()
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

  render()
  void refreshOriginAndConnect()
})()
