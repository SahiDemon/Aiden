/* Aiden update window: the Rust side pushes stages through window.__aidenUpdate(payload). */
;(function () {
  const root = document.getElementById('update')
  const title = document.getElementById('title')
  const detail = document.getElementById('detail')
  const eyebrow = document.getElementById('eyebrow')
  const ring = document.getElementById('ring-progress')
  const barFill = document.getElementById('bar-fill')
  const btnInstall = document.getElementById('btn-install')
  const btnLater = document.getElementById('btn-later')
  const btnClose = document.getElementById('btn-close')
  const steps = Array.from(document.querySelectorAll('.step'))
  const RING_LEN = 326.73
  const STEP_ORDER = ['download', 'verify', 'install', 'restart']

  const invoke = (cmd, args) => {
    const t = window.__TAURI_INTERNALS__
    return t && typeof t.invoke === 'function' ? t.invoke(cmd, args || {}) : Promise.resolve()
  }

  const setText = (el, text) => {
    if (el.textContent === text) return
    el.textContent = text
    el.classList.remove('swap')
    void el.offsetWidth
    el.classList.add('swap')
  }

  const setProgress = (fraction) => {
    const f = Math.max(0, Math.min(1, fraction))
    ring.style.strokeDashoffset = String(RING_LEN * (1 - f))
    barFill.style.width = (f * 100).toFixed(1) + '%'
  }

  const setStep = (active) => {
    const idx = STEP_ORDER.indexOf(active)
    steps.forEach((el) => {
      const i = STEP_ORDER.indexOf(el.dataset.step)
      el.dataset.state = idx < 0 ? '' : i < idx ? 'done' : i === idx ? 'active' : ''
    })
  }

  const buttons = (install, later, close) => {
    btnInstall.hidden = !install
    btnLater.hidden = !later
    btnClose.hidden = !close
  }

  const mb = (n) => (n / (1024 * 1024)).toFixed(1)

  const firstLine = (notes) => {
    const lines = String(notes || '').split(/\r?\n/).map((s) => s.trim())
    const bullet = lines.find((s) => /^[-*] /.test(s))
    const pick = bullet || lines.find((s) => s && !/^(#|\*\*.*\*\*$)/.test(s)) || ''
    return pick.replace(/^[-*>#\s]+/, '').replace(/\*\*/g, '').trim()
  }

  function render(p) {
    const stage = p.stage
    root.dataset.stage = stage
    root.dataset.indeterminate = 'false'

    switch (stage) {
      case 'checking':
        setText(eyebrow, 'Aiden update')
        setText(title, 'Checking for updates')
        setText(detail, 'Looking for a newer version on GitHub…')
        setProgress(0)
        setStep(null)
        buttons(false, false, false)
        break
      case 'available': {
        setText(eyebrow, `Version ${p.version} is ready`)
        setText(title, 'A new Aiden is here')
        const summary = firstLine(p.notes)
        setText(detail, summary || `You're on ${p.current}. Updating takes under a minute and Aiden reopens on its own.`)
        setProgress(0)
        setStep(null)
        buttons(true, true, false)
        btnInstall.focus()
        break
      }
      case 'downloading': {
        setText(eyebrow, 'Updating Aiden')
        setText(title, 'Downloading update')
        setStep('download')
        buttons(false, false, false)
        if (p.total) {
          setProgress(p.received / p.total)
          setText(detail, `${mb(p.received)} of ${mb(p.total)} MB`)
        } else {
          root.dataset.indeterminate = 'true'
          setText(detail, p.received ? `${mb(p.received)} MB downloaded` : 'Starting download…')
        }
        break
      }
      case 'verifying':
        setText(title, 'Verifying signature')
        setText(detail, 'Making sure this update really comes from Aiden.')
        setProgress(1)
        setStep('verify')
        break
      case 'installing':
        setText(title, 'Installing')
        setProgress(1)
        setText(detail, 'Closing Aiden and installing the new version. It reopens by itself.')
        setStep('install')
        window.setTimeout(() => {
          if (root.dataset.stage === 'installing') {
            render({ stage: 'restarting' })
          }
        }, 900)
        break
      case 'restarting':
        setText(title, 'Restarting Aiden')
        setText(detail, 'See you in a second.')
        setStep('restart')
        break
      case 'uptodate':
        setText(eyebrow, `Version ${p.current}`)
        setText(title, "You're up to date")
        setText(detail, 'Aiden checks again each time it starts.')
        setStep(null)
        buttons(false, false, true)
        btnClose.focus()
        break
      case 'error':
        setText(eyebrow, 'Update paused')
        setText(title, "Couldn't update")
        setText(detail, p.message || 'Something went wrong. Aiden will try again next time it starts.')
        setStep(null)
        setProgress(0)
        buttons(false, false, true)
        break
      default:
        break
    }
  }

  window.__aidenUpdate = render

  const leave = (cmd) => {
    root.dataset.stage = 'leaving'
    window.setTimeout(() => invoke(cmd), 380)
  }

  btnInstall.addEventListener('click', () => {
    render({ stage: 'downloading', received: 0, total: null })
    invoke('desktop_update_install')
  })
  btnLater.addEventListener('click', () => leave('desktop_update_later'))
  btnClose.addEventListener('click', () => leave('desktop_update_later'))
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && (!btnLater.hidden || !btnClose.hidden)) leave('desktop_update_later')
  })

  buttons(false, false, false)
  render({ stage: 'checking' })

  /* Gold dust drifting behind the card. */
  const canvas = document.getElementById('update-canvas')
  const ctx = canvas.getContext('2d')
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  let motes = []
  const resize = () => {
    const dpr = window.devicePixelRatio || 1
    canvas.width = canvas.clientWidth * dpr
    canvas.height = canvas.clientHeight * dpr
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    motes = Array.from({ length: 26 }, () => ({
      x: Math.random() * canvas.clientWidth,
      y: Math.random() * canvas.clientHeight,
      r: 0.6 + Math.random() * 1.6,
      v: 0.12 + Math.random() * 0.35,
      a: 0.15 + Math.random() * 0.45,
      p: Math.random() * Math.PI * 2,
    }))
  }
  let moteColor = '#a6edff'
  const readMoteColor = () => {
    moteColor = getComputedStyle(document.documentElement).getPropertyValue('--accent-hi').trim() || moteColor
  }
  readMoteColor()
  if (window.AidenTheme) window.AidenTheme.onChange(readMoteColor)
  const tick = (t) => {
    const w = canvas.clientWidth
    const h = canvas.clientHeight
    ctx.clearRect(0, 0, w, h)
    const busy = /downloading|verifying|installing|restarting/.test(root.dataset.stage)
    for (const m of motes) {
      m.y -= m.v * (busy ? 2.2 : 1)
      if (m.y < -4) {
        m.y = h + 4
        m.x = Math.random() * w
      }
      const twinkle = 0.55 + 0.45 * Math.sin(t / 700 + m.p)
      ctx.beginPath()
      ctx.globalAlpha = m.a * twinkle
      ctx.fillStyle = moteColor
      ctx.arc(m.x + Math.sin(t / 1500 + m.p) * 6, m.y, m.r, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.globalAlpha = 1
    window.requestAnimationFrame(tick)
  }
  resize()
  window.addEventListener('resize', resize)
  if (!reduce) window.requestAnimationFrame(tick)
})()
