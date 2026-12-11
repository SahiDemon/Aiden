/* =====================================================================
   Aiden startup entrance: emblem, AIDEN wordmark, status line, halo and the
   light-wisp / ember signature (2D canvas). Driven frame by frame by glow.js,
   which passes the master clock T and the timeline state S.
   ===================================================================== */
;(() => {
  'use strict'

  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x))
  const lerp = (a, b, t) => a + (b - a) * t
  const sstep = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t) }
  const outCubic = (t) => 1 - Math.pow(1 - t, 3)

  function mulberry32(a) {
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0
      let t = Math.imul(a ^ (a >>> 15), 1 | a)
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296
    }
  }

  // wisp / ember layout (deterministic seeds so the signature is always the same)
  const FIL = []
  ;(function build() {
    const r = mulberry32(1337)
    for (const side of [-1, 1]) {
      const n = 6
      for (let k = 0; k < n; k += 1) {
        const f = (k + r() * 0.6) / n
        FIL.push({
          side, a0: lerp(0.12, 0.78, f) + (r() - 0.5) * 0.18,
          L: (0.2 + r() * 0.26) * (k === 2 || k === 3 ? 1.25 : 1),
          sweep: lerp(-0.1, 1.5, r()) * (r() < 0.25 ? -0.6 : 1), delay: r() * 260,
          phase: r() * 6.28, w: 0.8 + r() * 0.7, bright: 0.7 + r() * 0.4,
        })
      }
      for (let k = 0; k < 3; k += 1) {
        FIL.push({
          side, a0: -1.15 - k * 0.18 + (r() - 0.5) * 0.1, L: 0.15 + r() * 0.05,
          sweep: 0.35 + r() * 0.3, delay: 220 + k * 70 + r() * 60, phase: r() * 6.28,
          w: 0.7, bright: 0.55, tail: true,
        })
      }
    }
  })()

  const EMB = []
  ;(function buildEmbers() {
    const r = mulberry32(4242)
    for (let i = 0; i < 170; i += 1) {
      EMB.push({
        f: Math.floor(r() * FIL.length), u: 0.25 + r() * 0.75,
        vx: (r() - 0.5) * 70, vy: -20 - r() * 60, life: 700 + r() * 1100,
        size: 0.6 + r() * 1.7, ph: r() * 6.28, jit: r() * 260,
      })
    }
  })()

  function filPoints(F, g, t, N, scale, ox, oy) {
    const L = F.L * scale * outCubic(g)
    const pts = []
    if (L < 1) return pts
    const curl = F.sweep * (1 + Math.pow(1 - g, 2) * 2.6)
    let x = ox + (F.side * Math.cos(F.a0) * 34 * scale) / 600
    let y = oy - (Math.sin(F.a0) * 34 * scale) / 600
    const ds = L / N
    for (let i = 0; i <= N; i += 1) {
      const u = i / N
      pts.push({ x, y })
      const e = F.a0 + curl * Math.pow(u, 1.35) + 0.07 * Math.sin(u * 7 + t * 0.0013 + F.phase) * u
      x += F.side * Math.cos(e) * ds
      y -= Math.sin(e) * ds
    }
    return pts
  }

  const rgba = (c, a) => `rgba(${(c[0] * 255) | 0},${(c[1] * 255) | 0},${(c[2] * 255) | 0},${a.toFixed(3)})`

  function create(root, filCanvas) {
    const $ = (id) => root.querySelector(id)
    const emb = $('#emblem-wrap')
    const halo = $('#halo')
    const status = $('#status')
    const letters = [...root.querySelectorAll('#word span')]
    const fx = filCanvas.getContext('2d')
    let FW = 0, FH = 0, FDPR = 1
    let palKey = null
    let dirty = false

    function applyPalette(P) {
      const key = P.css.join()
      if (key === palKey) return
      palKey = key
      ;['--c0', '--c1', '--c2', '--c3'].forEach((v, i) => root.style.setProperty(v, P.css[i]))
      root.querySelectorAll('.s-c1').forEach((s) => s.setAttribute('stop-color', P.css[1]))
      root.querySelectorAll('.s-c2').forEach((s) => s.setAttribute('stop-color', P.css[2]))
      root.querySelectorAll('.s-c3').forEach((s) => s.setAttribute('stop-color', P.css[3]))
    }

    function resize(w, h, dpr) {
      FW = w; FH = h; FDPR = dpr
      filCanvas.width = Math.round(w * dpr)
      filCanvas.height = Math.round(h * dpr)
    }

    function drawFilaments(T, P, S, fade) {
      fx.setTransform(FDPR, 0, 0, FDPR, 0, 0)
      fx.clearRect(0, 0, FW, FH)
      if (S.rm || S.filGrowT < 0) return
      const scale = Math.min(FW, FH)
      const ox = FW / 2
      const oy = FH * 0.44
      fx.globalCompositeOperation = 'lighter'
      fx.lineCap = 'round'
      const N = 44
      const dis = S.filDis

      for (const F of FIL) {
        const g = clamp((S.filGrowT - F.delay) / 1100)
        if (g <= 0) continue
        for (let s = 0; s < 3; s += 1) {
          const off = s - 1
          const pts = filPoints(F, g, T + s * 170, N, scale, ox, oy)
          if (pts.length < 2) continue
          for (let pass = 0; pass < 2; pass += 1) {
            for (let i = 1; i < pts.length; i += 1) {
              const u = i / (pts.length - 1)
              const front = 1 - dis * 1.25
              const m = 1 - sstep(front - 0.22, front, u)
              const prof = sstep(0, 0.1, u) * Math.pow(1 - u, 0.55)
              const tip = (1 - g) * Math.exp(-(1 - u) * 7) * 1.6
              const a = (prof + tip) * m * fade * S.filFade * F.bright * (s === 1 ? 1 : 0.55)
              if (a < 0.004) continue
              const nx = -(pts[i].y - pts[i - 1].y)
              const ny = pts[i].x - pts[i - 1].x
              const nl = Math.hypot(nx, ny) || 1
              const spread = off * (1.2 + 14 * u * u * u) * (F.tail ? 0.6 : 1) + Math.sin(u * 22 + T * 0.004 + F.phase + s * 2) * u * 2.2
              const x0 = pts[i - 1].x + (nx / nl) * spread * (u - 0.02)
              const y0 = pts[i - 1].y + (ny / nl) * spread * (u - 0.02)
              const x1 = pts[i].x + (nx / nl) * spread * u
              const y1 = pts[i].y + (ny / nl) * spread * u
              const heat = clamp(0.25 + prof * 0.6 + tip * 0.5)
              const c = heat > 0.6 ? P.c3 : heat > 0.35 ? P.c2 : P.c1
              fx.beginPath(); fx.moveTo(x0, y0); fx.lineTo(x1, y1)
              if (pass === 0) { fx.strokeStyle = rgba(P.c1, a * 0.085); fx.lineWidth = (9 + 8 * u) * F.w }
              else { fx.strokeStyle = rgba(c, a * 0.55); fx.lineWidth = (1.6 - u) * F.w + 0.35 }
              fx.stroke()
            }
          }
        }
      }
      if (S.filDisT >= 0) {
        for (const E of EMB) {
          const F = FIL[E.f]
          const born = S.filDisStart + (S.filDisDur * (1 - E.u)) / 1.25 + E.jit * 0.4
          const age = T - born
          if (age < 0 || age > E.life) continue
          const pts = filPoints(F, 1, born, 20, scale, ox, oy)
          const p = pts[Math.round(E.u * 20)]
          if (!p) continue
          const k = age / 1000
          const x = p.x + E.vx * k + Math.sin(E.ph + age * 0.004) * 6 * k
          const y = p.y + E.vy * k - 26 * k * k
          const lf = 1 - age / E.life
          const a = Math.pow(lf, 1.4) * (0.6 + 0.4 * Math.sin(E.ph + age * 0.03)) * fade * S.filFade
          const rad = E.size * (0.6 + 0.4 * lf)
          fx.fillStyle = rgba(P.c1, a * 0.18); fx.beginPath(); fx.arc(x, y, rad * 4, 0, 6.283); fx.fill()
          fx.fillStyle = rgba(lf > 0.5 ? P.c3 : P.c2, a * 0.9); fx.beginPath(); fx.arc(x, y, rad, 0, 6.283); fx.fill()
        }
      }
      fx.globalCompositeOperation = 'source-over'
    }

    // lv: 0..1 visibility multiplier (leave / yield fades); leaveK: 0..1 exit progress
    function draw(T, S, P, lv, leaveK) {
      dirty = true
      root.style.display = 'block'
      applyPalette(P)
      const lb = 18 * leaveK
      emb.style.opacity = (S.embOp * lv).toFixed(3)
      emb.style.filter = `blur(${(S.embBlur + lb).toFixed(2)}px) brightness(${S.embBright.toFixed(3)}) drop-shadow(0 0 ${(14 * S.embOp).toFixed(1)}px ${P.css[2]}88)`
      emb.style.transform = `translateY(${S.embY.toFixed(2)}px)`
      halo.style.opacity = (S.halo * lv * 0.9).toFixed(3)
      letters.forEach((el, i) => {
        const l = S.letters[i]
        el.style.opacity = (l.op * lv).toFixed(3)
        el.style.filter = `blur(${(l.blur + 14 * leaveK).toFixed(2)}px)`
        el.style.transform = `translateY(${l.y.toFixed(2)}px)`
      })
      status.style.opacity = (S.status.op * lv).toFixed(3)
      status.style.filter = `blur(${S.status.blur.toFixed(2)}px)`
      drawFilaments(T, P, S, lv)
    }

    function clear() {
      if (!dirty) return
      dirty = false
      fx.setTransform(1, 0, 0, 1, 0, 0)
      fx.clearRect(0, 0, filCanvas.width, filCanvas.height)
      emb.style.opacity = '0'; emb.style.filter = 'none'
      halo.style.opacity = '0'
      letters.forEach((el) => { el.style.opacity = '0'; el.style.filter = 'none' })
      status.style.opacity = '0'; status.style.filter = 'none'
      root.style.display = 'none'
    }

    return { draw, clear, resize }
  }

  window.AidenEntrance = { create }
})()
