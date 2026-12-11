// Aiden Setup window. The Rust side reports progress through window.__aidenSetup(event);
// this file turns those events into one continuous, choreographed animation.
;(() => {
  const $ = (id) => document.getElementById(id)
  const root = $('setup')
  const card = $('card')
  const canvas = $('silk')
  const ringEl = $('ring')
  const ringFill = $('ring-fill')
  const ringComet = $('ring-comet')
  const orbit = $('orbit')
  const mark = $('mark')
  const sheen = $('sheen')
  const spark = $('spark')
  const flash = $('flash')
  const bloom = $('bloom')
  const titleEl = $('title')
  const detailEl = $('detail')
  const rail = $('rail')
  const railFill = $('rail-fill')
  const steps = [...document.querySelectorAll('.rail-step')]
  const problem = $('problem')
  const problemText = $('problem-text')
  const confirmPanel = $('confirm')
  const toast = $('toast')
  const chrome = document.querySelector('.chrome')

  // Theme (Blue default; Phoenix when the saved desktop setting says so).
  const themeColors = { accent: '#61a4ff', hi: '#a6edff', rgb: '97,164,255', spark: '#dff7ff' }
  function readThemeColors() {
    const css = getComputedStyle(document.documentElement)
    const pick = (name, fallback) => css.getPropertyValue(name).trim() || fallback
    themeColors.accent = pick('--accent', themeColors.accent)
    themeColors.hi = pick('--accent-hi', themeColors.hi)
    themeColors.rgb = pick('--accent-rgb', '97, 164, 255').replace(/\s+/g, '')
    themeColors.spark = pick('--accent-hi', themeColors.spark)
    if (typeof resetEdges === 'function') resetEdges()
  }
  function applyThemeName(name, surface) {
    document.documentElement.setAttribute('data-theme', name === 'phoenix' ? 'phoenix' : 'blue')
    if (surface === 'amoled') document.documentElement.setAttribute('data-surface', 'amoled')
    else document.documentElement.removeAttribute('data-surface')
    readThemeColors()
  }

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const CIRC = 2 * Math.PI * 70
  const EASE_OUT = 'cubic-bezier(0.16, 1, 0.3, 1)'
  const EASE_IN_OUT = 'cubic-bezier(0.65, 0, 0.35, 1)'
  const MIN_DWELL = 720 // ms each stage stays on screen, so fast stages still read

  // Overall progress bands for each backend stage.
  const BANDS = {
    preparing: [0, 0.045],
    downloading: [0.045, 0.74],
    verifying: [0.74, 0.79],
    closing: [0.79, 0.81],
    installing: [0.81, 0.985],
    done: [1, 1],
  }
  const STEP_OF = { preparing: 0, downloading: 1, verifying: 1, closing: 2, installing: 2, done: 3 }
  const CREEPING = new Set(['preparing', 'verifying', 'closing'])

  function invoke(cmd, args = {}) {
    const internals = window.__TAURI_INTERNALS__
    if (internals && typeof internals.invoke === 'function') return internals.invoke(cmd, args)
    return Promise.resolve(null)
  }
  const win = (cmd) => invoke(`plugin:window|${cmd}`, { label: 'setup' }).catch(() => {})

  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v))
  const wait = (ms) => new Promise((r) => setTimeout(r, reduced ? 0 : ms))
  function anim(el, frames, opts) {
    if (reduced) {
      const last = frames[frames.length - 1]
      Object.assign(el.style, last)
      return { finished: Promise.resolve() }
    }
    return el.animate(frames, { fill: 'forwards', easing: EASE_OUT, ...opts })
  }

  // ---------------------------------------------------------------------------
  // State

  let stage = 'intro'
  let stageSince = 0
  const pending = []
  const latest = {}
  let target = 0
  let shown = 0
  let creepFrom = 0
  let completing = false
  let exiting = false
  let downloadSpeed = 0
  let burstAt = -1
  let toastTimer = null
  let installNote = 0
  let slowInstall = false
  // The silent installer reports no steps, so these rotate while it works.
  const INSTALL_NOTES = [
    'Unpacking Aiden',
    'Setting up the voice engine and wake word',
    'Adding Aiden to Start and your desktop',
    'Almost there',
  ]
  let cancelFallback = null

  function setRoot(name, value) {
    root.dataset[name] = value
  }

  // ---------------------------------------------------------------------------
  // Text that changes with a soft blur/slide instead of snapping

  function swapText(el, html) {
    if (el._text === html) return
    el._text = html
    if (reduced || !el._shown) {
      el.innerHTML = html
      return
    }
    el._swap = (el._swap || 0) + 1
    const token = el._swap
    el.animate(
      [
        { opacity: 1, transform: 'translateY(0)', filter: 'blur(0px)' },
        { opacity: 0, transform: 'translateY(-5px)', filter: 'blur(3px)' },
      ],
      { duration: 150, easing: 'ease-in', fill: 'forwards' },
    ).finished.then(() => {
      if (token !== el._swap) return
      el.innerHTML = el._text
      el.animate(
        [
          { opacity: 0, transform: 'translateY(6px)', filter: 'blur(3px)' },
          { opacity: 1, transform: 'translateY(0)', filter: 'blur(0px)' },
        ],
        { duration: 340, easing: EASE_OUT, fill: 'forwards' },
      )
    })
  }

  // Live numbers (download size, speed) update in place without animating.
  function setLive(el, html) {
    el._text = html
    if (!el._swap || el.getAnimations().every((a) => a.playState === 'finished')) el.innerHTML = html
  }

  function setStep(index, allDone = false) {
    steps.forEach((s, i) => {
      s.classList.toggle('is-done', allDone || i < index)
      s.classList.toggle('is-active', !allDone && i === index)
    })
    const pct = (Math.min(index, 3) / 3) * 100
    railFill.style.transition = reduced ? 'none' : 'width 700ms cubic-bezier(0.65, 0, 0.35, 1)'
    railFill.style.width = `${pct}%`
  }

  // ---------------------------------------------------------------------------
  // Formatting

  function mb(bytes) {
    const v = bytes / 1048576
    return v >= 100 ? v.toFixed(0) + ' MB' : v.toFixed(1) + ' MB'
  }
  function eta(seconds) {
    if (!isFinite(seconds) || seconds <= 0) return ''
    if (seconds < 10) return 'a few seconds left'
    if (seconds < 90) return `${Math.round(seconds / 5) * 5} s left`
    return `about ${Math.round(seconds / 60)} min left`
  }

  // ---------------------------------------------------------------------------
  // Stage handling

  function enter(name, e) {
    stage = name
    stageSince = performance.now()
    setRoot('stage', name)
    setRoot('busy', String(CREEPING.has(name) || name === 'installing'))
    creepFrom = performance.now()
    if (STEP_OF[name] !== undefined) setStep(STEP_OF[name])

    switch (name) {
      case 'preparing':
        swapText(titleEl, 'Getting things ready')
        swapText(detailEl, 'Finding the newest Aiden')
        break
      case 'downloading':
        swapText(titleEl, e && e.upgrade ? 'Downloading the update' : `Downloading Aiden${e && e.version ? ' ' + e.version : ''}`)
        swapText(detailEl, 'Connecting')
        break
      case 'verifying':
        swapText(titleEl, 'Checking the download')
        swapText(detailEl, 'Making sure it’s signed by Aiden')
        break
      case 'closing':
        swapText(titleEl, 'Closing Aiden')
        swapText(detailEl, 'It opens again when setup is done')
        break
      case 'installing':
        swapText(titleEl, 'Installing')
        swapText(detailEl, INSTALL_NOTES[0])
        installNote = 0
        break
      case 'done':
        target = 1
        if (!(e && e.upToDate)) swapText(detailEl, 'Finishing up')
        break
    }
    if (e) live(e)
  }

  function live(e) {
    const [a, b] = BANDS[e.stage] || [0, 0]
    if (e.stage === 'downloading') {
      if (e.reconnecting) {
        setLive(detailEl, 'Connection dropped. Reconnecting…')
        return
      }
      if (e.total) {
        target = Math.max(target, a + (b - a) * clamp(e.received / e.total))
        downloadSpeed = e.speed || 0
        const parts = [`<em>${mb(e.received)}</em> of ${mb(e.total)}`]
        if (e.speed > 0) {
          parts.push(`${(e.speed / 1048576).toFixed(1)} MB/s`)
          const settled = performance.now() - stageSince > 2500 && e.received > e.total * 0.02
          const left = settled ? eta((e.total - e.received) / e.speed) : ''
          if (left) parts.push(left)
        }
        if (stage === 'downloading' && performance.now() - stageSince > 520) setLive(detailEl, parts.join(' · '))
      } else if (e.received) {
        setLive(detailEl, `<em>${mb(e.received)}</em> downloaded`)
      }
    } else if (e.stage === 'installing') {
      target = Math.max(target, a + (b - a) * clamp(e.progress || 0))
      if (e.slow && !slowInstall) {
        slowInstall = true
        swapText(detailEl, 'Still working. Security software may be scanning the new files.')
      } else if (!slowInstall) {
        const note = Math.min(INSTALL_NOTES.length - 1, Math.floor((performance.now() - stageSince) / 6500))
        if (note !== installNote) {
          installNote = note
          swapText(detailEl, INSTALL_NOTES[note])
        }
      }
    }
  }

  window.__aidenSetup = (e) => {
    if (!e) return
    if (e.type === 'closeRequested') {
      onClose()
      return
    }
    if (e.stage === 'error') {
      pending.length = 0
      fail(e)
      return
    }
    latest[e.stage] = e
    if (e.stage === stage) live(e)
    else if (!pending.includes(e.stage)) pending.push(e.stage)
  }

  function pump(now) {
    if (!pending.length || completing || exiting || stage === 'error') return
    if (stage !== 'intro' && now - stageSince < MIN_DWELL) return
    const next = pending.shift()
    enter(next, latest[next])
  }

  // ---------------------------------------------------------------------------
  // Frame loop: ring, comet and silk waves

  const ctx = canvas.getContext('2d')
  let W = 0
  let H = 0
  let wavePhase = 0
  let amp = 0
  let cometAngle = 0
  let last = performance.now()
  const born = last
  const motes = Array.from({ length: 22 }, (_, i) => ({
    x: (i + 0.5) / 22,
    y: 0.22 + ((i * 37) % 44) / 100,
    r: 0.8 + (i % 3) * 0.55,
    speed: 0.012 + (i % 5) * 0.005,
    phase: i * 1.3,
  }))
  let sparks = []
  let edgeHi = null
  let edgeLo = null

  function resetEdges() {
    edgeHi = edgeLo = null
  }

  function resize() {
    const rect = canvas.getBoundingClientRect()
    W = rect.width
    H = rect.height
    const ratio = Math.min(window.devicePixelRatio || 1, 2.5)
    canvas.width = Math.round(W * ratio)
    canvas.height = Math.round(H * ratio)
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    edgeHi = edgeLo = null
  }

  function burst() {
    burstAt = performance.now()
    const cx = W / 2
    const cy = 148
    sparks = Array.from({ length: 46 }, (_, i) => {
      const angle = (i / 46) * Math.PI * 2 + Math.random() * 0.3
      const speed = 70 + Math.random() * 190
      return { x: cx, y: cy, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed * 0.8, r: 0.7 + Math.random() * 1.6, life: 0.9 + Math.random() * 0.7 }
    })
  }

  function frame(now) {
    const dt = Math.min(now - last, 64) / 1000
    last = now
    pump(now)

    // Waiting stages creep forward slowly, so the ring never looks frozen.
    if (CREEPING.has(stage)) {
      const [a, b] = BANDS[stage]
      const t = (now - creepFrom) / 1000
      target = Math.max(target, a + (b - a) * 0.92 * (1 - Math.exp(-t / 2.4)))
    }

    // Critically damped follow: smooth, never overshoots, catches up quickly.
    const k = reduced ? 1 : 1 - Math.exp(-dt * 5.5)
    shown += (target - shown) * k
    if (Math.abs(target - shown) < 0.0004) shown = target
    ringFill.style.strokeDashoffset = String(CIRC * (1 - shown))

    if (root.dataset.busy === 'true') {
      cometAngle = (cometAngle + dt * 200) % 360
      ringComet.style.transform = `rotate(${cometAngle}deg)`
    }

    if (stage === 'done' && !completing && shown > 0.996) complete()

    drawSilk(now, dt)
    requestAnimationFrame(frame)
  }

  function drawSilk(now, dt) {
    if (!W) return
    const age = (now - born) / 1000
    let targetAmp = 16
    let speed = 1.0
    if (stage === 'intro') {
      targetAmp = 14 * clamp((age - 0.25) / 0.9)
      speed = 0.8
    } else if (stage === 'downloading') {
      targetAmp = 15 + 13 * clamp(downloadSpeed / (10 * 1048576))
      speed = 1.1 + 1.1 * clamp(downloadSpeed / (10 * 1048576))
    } else if (stage === 'installing' || stage === 'closing') {
      targetAmp = 22
      speed = 1.6
    } else if (stage === 'done') {
      const since = burstAt > 0 ? (now - burstAt) / 1000 : 0
      targetAmp = since < 0.5 ? 34 : 11
      speed = since < 0.7 ? 2.4 : 0.8
    } else if (stage === 'error') {
      targetAmp = 4
      speed = 0.3
    }
    if (exiting) {
      targetAmp = 0
      speed = 0.4
    }
    amp += (targetAmp - amp) * (1 - Math.exp(-dt * 3.2))
    wavePhase += dt * speed

    ctx.clearRect(0, 0, W, H)
    const cy = 148
    if (!edgeHi) {
      const mk = (c) => {
        const g = ctx.createLinearGradient(0, 0, W, 0)
        g.addColorStop(0, `rgba(${themeColors.rgb},0)`)
        g.addColorStop(0.18, c)
        g.addColorStop(0.82, c)
        g.addColorStop(1, `rgba(${themeColors.rgb},0)`)
        return g
      }
      edgeHi = mk(themeColors.hi)
      edgeLo = mk(themeColors.accent)
    }
    const intro = clamp((age - 0.2) / 0.8)
    for (let line = 0; line < 7; line += 1) {
      ctx.beginPath()
      for (let x = 0; x <= W; x += 3) {
        const n = x / W
        const env = Math.pow(Math.sin(Math.PI * n), 2)
        const y = cy + env * amp * (Math.sin(n * 11.5 + wavePhase + line * 0.34) + 0.42 * Math.sin(n * 20 - wavePhase * 0.75 + line * 0.24))
        if (x === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      ctx.strokeStyle = line === 0 ? edgeHi : edgeLo
      ctx.globalAlpha = Math.max(0.05, (stage === 'error' ? 0.3 : 0.5) - line * 0.06) * intro
      ctx.lineWidth = line === 0 ? 1.7 : 1
      ctx.stroke()
    }

    for (const m of motes) {
      const mx = ((m.x + age * m.speed) % 1) * W
      const my = m.y * H + Math.sin(age * 1.6 + m.phase) * 8
      ctx.beginPath()
      ctx.arc(mx, my, m.r, 0, Math.PI * 2)
      ctx.fillStyle = themeColors.hi
      ctx.globalAlpha = Math.max(0, Math.sin(Math.PI * (mx / W)) * 0.3 * intro)
      ctx.fill()
    }

    if (sparks.length) {
      const t = (now - burstAt) / 1000
      for (const s of sparks) {
        const life = clamp(1 - t / s.life)
        if (life <= 0) continue
        const drag = Math.exp(-t * 2.2)
        const dist = (1 - drag) / 2.2
        ctx.beginPath()
        ctx.arc(s.x + s.vx * dist, s.y + s.vy * dist, s.r * (0.6 + life * 0.6), 0, Math.PI * 2)
        ctx.fillStyle = themeColors.spark
        ctx.globalAlpha = life * 0.9
        ctx.fill()
      }
      if (t > 2) sparks = []
    }
    ctx.globalAlpha = 1
  }

  // ---------------------------------------------------------------------------
  // Sound: the same warm bloom chord as Aiden's splash

  let audio = null
  function warmAudio() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext
      if (AudioCtx && !audio) audio = new AudioCtx()
    } catch {
      audio = null
    }
  }

  function chord(freqs, { gain = 0.05, length = 0.8, bright = 2400 } = {}) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext
      if (!AudioCtx) return
      audio = audio || new AudioCtx()
      const ac = audio
      if (ac.state === 'suspended') ac.resume().catch(() => {})
      const now = ac.currentTime + 0.03
      const filter = ac.createBiquadFilter()
      filter.type = 'lowpass'
      filter.frequency.setValueAtTime(680, now)
      filter.frequency.exponentialRampToValueAtTime(bright, now + 0.3)
      filter.frequency.exponentialRampToValueAtTime(900, now + length)
      const master = ac.createGain()
      master.gain.setValueAtTime(0.0001, now)
      master.gain.linearRampToValueAtTime(gain, now + 0.12)
      master.gain.exponentialRampToValueAtTime(0.0001, now + length)
      filter.connect(master)
      master.connect(ac.destination)
      freqs.forEach((f, i) => {
        const osc = ac.createOscillator()
        const g = ac.createGain()
        osc.type = i === 0 ? 'triangle' : 'sine'
        osc.frequency.setValueAtTime(f * 0.985, now + i * 0.04)
        osc.frequency.exponentialRampToValueAtTime(f, now + i * 0.04 + 0.18)
        g.gain.setValueAtTime(i < 2 ? 0.34 : 0.16, now)
        osc.connect(g)
        g.connect(filter)
        osc.start(now + i * 0.04)
        osc.stop(now + length + 0.05)
      })
    } catch {
      // No audio device: stay silent.
    }
  }

  // ---------------------------------------------------------------------------
  // Choreography

  async function intro() {
    anim(card, [
      { opacity: 0, transform: 'translateY(14px) scale(0.965)' },
      { opacity: 1, transform: 'translateY(0) scale(1)' },
    ], { duration: 640 })

    await wait(200)
    // The logo ignites from a point of light.
    anim(spark, [
      { opacity: 0, transform: 'scale(0.2)' },
      { opacity: 1, transform: 'scale(1)', offset: 0.35 },
      { opacity: 0, transform: 'scale(3.2)' },
    ], { duration: 620, easing: 'ease-out' })
    chord([293.66, 440.0, 659.25, 739.99], { gain: 0.045, length: 0.8 })

    await wait(140)
    anim(flash, [
      { opacity: 0, transform: 'scale(0.25)' },
      { opacity: 0.85, transform: 'scale(0.8)', offset: 0.3 },
      { opacity: 0, transform: 'scale(1.15)' },
    ], { duration: 900, easing: 'ease-out' })
    anim(mark, [
      { opacity: 0, transform: 'scale(0.5)', filter: 'blur(8px)' },
      { opacity: 1, transform: 'scale(1.05)', filter: 'blur(0px)', offset: 0.6 },
      { opacity: 1, transform: 'scale(1)', filter: 'blur(0px)' },
    ], { duration: 820 })

    await wait(110)
    anim(ringEl, [
      { opacity: 0, transform: 'rotate(-90deg) scale(0.78)' },
      { opacity: 1, transform: 'rotate(-90deg) scale(1)' },
    ], { duration: 820 })

    await wait(120)
    anim(orbit, [{ opacity: 0 }, { opacity: 1 }], { duration: 900 })
    if (!reduced) {
      orbit.animate([{ transform: 'rotate(0deg)' }, { transform: 'rotate(360deg)' }], { duration: 48000, iterations: Infinity })
    }
    anim(sheen, [{ transform: 'translateX(-130%)' }, { transform: 'translateX(130%)' }], { duration: 1150, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' })

    await wait(120)
    anim(chrome, [{ opacity: 0 }, { opacity: 1 }], { duration: 500 })
    titleEl.innerHTML = 'Getting things ready'
    titleEl._text = titleEl.innerHTML
    detailEl.innerHTML = 'Finding the newest Aiden'
    detailEl._text = detailEl.innerHTML
    const textIn = [
      { opacity: 0, transform: 'translateY(8px)', filter: 'blur(4px)' },
      { opacity: 1, transform: 'translateY(0)', filter: 'blur(0px)' },
    ]
    anim(titleEl, textIn, { duration: 560 })
    await wait(70)
    anim(detailEl, textIn, { duration: 560 })
    titleEl._shown = detailEl._shown = true

    await wait(90)
    anim(rail, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: 560 })
    setStep(0)

    await wait(180)
    start()
  }

  function start() {
    target = 0
    enter('preparing')
    invoke('setup_start').catch((err) => fail({ kind: 'other', message: String(err) }))
  }

  async function complete() {
    completing = true
    const upToDate = latest.done && latest.done.upToDate
    setRoot('busy', 'false')
    setStep(3, false)

    // The finished ring flares, then folds into the logo.
    anim(ringFill, [{ strokeWidth: 3 }, { strokeWidth: 6 }, { strokeWidth: 3 }], { duration: 420, easing: 'ease-out' })
    await wait(260)
    anim(ringEl, [
      { opacity: 1, transform: 'rotate(-90deg) scale(1)' },
      { opacity: 0, transform: 'rotate(-90deg) scale(0.52)' },
    ], { duration: 620, easing: EASE_IN_OUT })
    anim(orbit, [{ opacity: 1 }, { opacity: 0 }], { duration: 500 })

    await wait(420)
    // Completion bloom.
    burst()
    chord([293.66, 440.0, 587.33, 880.0, 1108.73], { gain: 0.06, length: 1.2, bright: 3200 })
    anim(mark, [
      { transform: 'scale(1)' },
      { transform: 'scale(1.14)', offset: 0.35 },
      { transform: 'scale(0.98)', offset: 0.7 },
      { transform: 'scale(1)' },
    ], { duration: 760, easing: 'ease-out' })
    anim(bloom, [
      { opacity: 0.95, transform: 'scale(0.5)' },
      { opacity: 0, transform: 'scale(2.1)' },
    ], { duration: 1000 })
    anim(flash, [
      { opacity: 0, transform: 'scale(0.4)' },
      { opacity: 0.9, transform: 'scale(0.9)', offset: 0.25 },
      { opacity: 0, transform: 'scale(1.3)' },
    ], { duration: 1100, easing: 'ease-out' })
    anim(sheen, [{ transform: 'translateX(-130%)' }, { transform: 'translateX(130%)' }], { duration: 1000, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' })
    setStep(3, true)
    swapText(titleEl, upToDate ? 'Aiden is up to date' : 'Aiden is ready')
    swapText(detailEl, 'Opening Aiden…')

    await wait(1250)
    const opened = await invoke('setup_launch')
    if (opened === false) {
      showProblem('Aiden is installed, but it didn’t open. Open it from the Start menu.', 'Installed', { retry: false })
      return
    }
    // Hand off: Aiden's own splash appears while this window dissolves.
    await wait(380)
    exitApp()
  }

  async function exitApp() {
    if (exiting) return
    exiting = true
    setRoot('stage', 'exiting')
    await anim(card, [
      { opacity: 1, transform: 'translateY(0) scale(1)', filter: 'blur(0px)' },
      { opacity: 0, transform: 'translateY(-8px) scale(1.035)', filter: 'blur(4px)' },
    ], { duration: 480, easing: 'cubic-bezier(0.4, 0, 1, 1)' }).finished
    invoke('setup_exit')
  }

  const FAIL_TITLES = {
    network: 'Can’t reach GitHub',
    verify: 'The download didn’t check out',
    disk: 'Not enough disk space',
    install: 'The install didn’t finish',
  }

  function fail(e) {
    if (e.kind === 'cancelled') {
      clearTimeout(cancelFallback)
      exitApp()
      return
    }
    stage = 'error'
    setRoot('stage', 'error')
    setRoot('busy', 'false')
    hidePanel(confirmPanel)
    anim(mark, [
      { transform: 'translateX(0)' },
      { transform: 'translateX(-5px)', offset: 0.2 },
      { transform: 'translateX(4px)', offset: 0.45 },
      { transform: 'translateX(-2px)', offset: 0.7 },
      { transform: 'translateX(0)' },
    ], { duration: 460, easing: 'ease-out' })
    const safe = e.kind === 'network' || e.kind === 'verify' || e.kind === 'disk'
    showProblem(e.message || 'Something went wrong.', FAIL_TITLES[e.kind] || 'Setup couldn’t finish', {
      retry: true,
      detail: safe ? 'Nothing was changed on your PC.' : 'The log has the details.',
    })
  }

  function showProblem(message, title, { retry = true, detail = '' } = {}) {
    swapText(titleEl, title)
    swapText(detailEl, detail || '&nbsp;')
    problemText.textContent = message
    $('btn-retry').hidden = !retry
    showPanel(problem)
  }

  function showPanel(panel) {
    panel.hidden = false
    anim(panel, [
      { opacity: 0, transform: 'translateY(10px) scale(0.98)' },
      { opacity: 1, transform: 'translateY(0) scale(1)' },
    ], { duration: 380 })
  }

  function hidePanel(panel) {
    if (panel.hidden) return
    anim(panel, [{ opacity: 1 }, { opacity: 0, transform: 'translateY(6px)' }], { duration: 180, easing: 'ease-in' }).finished.then(() => {
      panel.hidden = true
    })
  }

  function showToast() {
    toast.hidden = false
    anim(toast, [{ opacity: 0, transform: 'translate(-50%, 6px)' }, { opacity: 1, transform: 'translate(-50%, 0)' }], { duration: 300 })
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => {
      anim(toast, [{ opacity: 1 }, { opacity: 0 }], { duration: 300 }).finished.then(() => (toast.hidden = true))
    }, 2600)
  }

  // ---------------------------------------------------------------------------
  // Controls

  function onClose() {
    if (exiting || completing) return
    if (stage === 'error' || stage === 'intro') {
      exitApp()
      return
    }
    if (stage === 'closing' || stage === 'installing' || stage === 'done') {
      showToast()
      return
    }
    if (!confirmPanel.hidden) {
      hidePanel(confirmPanel)
      setRoot('confirm', 'false')
      return
    }
    setRoot('confirm', 'true')
    showPanel(confirmPanel)
    setTimeout(() => $('btn-keep').focus({ preventScroll: true }), 50)
  }

  $('btn-close').addEventListener('click', onClose)
  $('btn-min').addEventListener('click', () => win('minimize'))
  $('btn-keep').addEventListener('click', () => {
    hidePanel(confirmPanel)
    setRoot('confirm', 'false')
  })
  $('btn-stop').addEventListener('click', async () => {
    const ok = await invoke('setup_cancel')
    if (ok === false) {
      hidePanel(confirmPanel)
      setRoot('confirm', 'false')
      showToast()
      return
    }
    // The backend answers with a "cancelled" error; leave anyway if it's slow to.
    cancelFallback = setTimeout(async () => {
      if (!(await invoke('setup_busy'))) exitApp()
    }, 2500)
  })
  $('btn-retry').addEventListener('click', () => {
    hidePanel(problem)
    pending.length = 0
    stage = 'retry'
    setStep(0)
    start()
  })
  $('btn-log').addEventListener('click', () => invoke('setup_open_log'))
  $('btn-full').addEventListener('click', () => invoke('setup_open_releases'))

  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') onClose()
    if (ev.key === 'Enter' && stage === 'error' && !problem.hidden && !$('btn-retry').hidden && !ev.target.closest('button')) $('btn-retry').click()
  })

  // Drag the window from anywhere that isn't a control.
  card.addEventListener('mousedown', (ev) => {
    if (ev.button !== 0 || ev.target.closest('button, .panel-text')) return
    win('start_dragging')
  })
  document.addEventListener('contextmenu', (ev) => ev.preventDefault())

  // ---------------------------------------------------------------------------
  // Boot: paint one transparent frame, show the window, then play the intro.

  resize()
  window.addEventListener('resize', resize)
  ringFill.style.strokeDasharray = String(CIRC)
  ringFill.style.strokeDashoffset = String(CIRC)
  requestAnimationFrame(() =>
    requestAnimationFrame(async () => {
      warmAudio()
      try {
        const savedTheme = await invoke('setup_theme')
        let savedSurface = 'normal'
        try { savedSurface = await invoke('setup_surface') } catch { /* keep normal */ }
        applyThemeName(savedTheme, savedSurface)
      } catch {
        // keep Blue
      }
      await win('show')
      await win('set_focus')
      requestAnimationFrame(frame)
      intro()
    }),
  )
})()
