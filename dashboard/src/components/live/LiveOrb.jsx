import React, { useEffect, useRef } from 'react'

/**
 * Hero orb. One 2D canvas, redrawn every animation frame from `levelsRef` (never through React state).
 * Each Live state has its own visual; states cross-fade through eased weights so nothing pops.
 */
const GROUPS = { preparing: 'connecting', connecting: 'connecting', reconnecting: 'connecting', listening: 'listening', thinking: 'thinking', speaking: 'speaking' }
const KEYS = ['idle', 'connecting', 'listening', 'thinking', 'speaking']
const TAU = Math.PI * 2
const FALLBACK = { accent: [211, 176, 113], hi: [227, 201, 145], bg: [23, 25, 20], ink: [240, 238, 230] }

function parseColor(value, fallback) {
  const v = (value || '').trim()
  let m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v)
  if (m) {
    const h = m[1].length === 3 ? m[1].split('').map(c => c + c).join('') : m[1]
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)]
  }
  m = /rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/.exec(v)
  return m ? [+m[1], +m[2], +m[3]] : fallback
}
const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a))})`
const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t))

export function readPalette() {
  if (typeof document === 'undefined' || !window.getComputedStyle) return { ...FALLBACK, deep: mix(FALLBACK.accent, FALLBACK.bg, 0.7) }
  const style = window.getComputedStyle(document.documentElement)
  const accent = parseColor(style.getPropertyValue('--amber'), FALLBACK.accent)
  const hi = parseColor(style.getPropertyValue('--accent-hover'), FALLBACK.hi)
  const bg = parseColor(style.getPropertyValue('--app-bg'), FALLBACK.bg)
  const ink = parseColor(style.getPropertyValue('--ink'), FALLBACK.ink)
  return { accent, hi, bg, ink, deep: mix(accent, bg, 0.72) }
}

function makeParticles() {
  let seed = 7
  const rand = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 }
  return Array.from({ length: 18 }, (_, i) => ({
    a: rand() * TAU, sp: (0.5 + rand() * 0.9) * (i % 2 ? 1 : -1), rad: 1.34 + rand() * 0.42,
    tilt: rand() * Math.PI, size: 1 + rand() * 1.9, ph: rand() * TAU,
  }))
}

export default function LiveOrb({ status = 'idle', muted = false, levelsRef, pulseKey = 0, className = '' }) {
  const canvasRef = useRef(null)
  const live = useRef({ status, muted, pulseKey })
  useEffect(() => { live.current = { status, muted, pulseKey } }, [status, muted, pulseKey])

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas && canvas.getContext ? canvas.getContext('2d') : null
    if (!ctx) return undefined
    const parent = canvas.parentElement
    let w = 0, h = 0, dpr = 1, raf = 0, last = 0, stamp = '', palette = readPalette()
    const reduceQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null
    let reduced = !!(reduceQuery && reduceQuery.matches)
    const onReduce = event => { reduced = event.matches; stamp = '' }
    if (reduceQuery && reduceQuery.addEventListener) reduceQuery.addEventListener('change', onReduce)
    const particles = makeParticles()
    const s = { t: 0, ripple: 0, inL: 0, outL: 0, muted: 0, dim: 1, snap: 0, pulse: live.current.pulseKey, wt: { idle: 1, connecting: 0, listening: 0, thinking: 0, speaking: 0 } }

    const resize = () => {
      const nw = parent ? parent.clientWidth : 0
      const nh = parent ? parent.clientHeight : 0
      const nd = Math.min(window.devicePixelRatio || 1, 2)
      if (!nw || !nh || (nw === w && nh === h && nd === dpr)) return
      w = nw; h = nh; dpr = nd
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      stamp = ''
    }
    resize()
    let observer = null
    if (typeof ResizeObserver !== 'undefined' && parent) { observer = new ResizeObserver(resize); observer.observe(parent) }
    else window.addEventListener('resize', resize)
    const onTheme = () => { palette = readPalette(); stamp = '' }
    window.addEventListener('aiden-theme-change', onTheme)

    const blobPath = (cx, cy, radius, amp, t, phase, hiss) => {
      const n = 96
      ctx.beginPath()
      for (let i = 0; i <= n; i++) {
        const a = (i / n) * TAU
        const d = Math.sin(3 * a + t * 1.7 + phase) * 0.55 + Math.sin(5 * a - t * 2.3 + 1.3 + phase) * 0.3
          + Math.sin(2 * a + t * 1.1 - phase) * 0.45 + Math.sin(9 * a + t * 3.4 + phase) * 0.18 * hiss
        const r = radius * (1 + d * amp)
        const x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
      }
      ctx.closePath()
    }

    const particle = (p, cx, cy, R, t, front, alpha) => {
      const ang = p.a + t * p.sp * 0.8
      const depth = Math.sin(ang)
      if ((depth >= 0) !== front) return
      const ox = Math.cos(ang) * R * p.rad, oy = Math.sin(ang) * R * p.rad * 0.4
      const x = cx + ox * Math.cos(p.tilt) - oy * Math.sin(p.tilt)
      const y = cy + ox * Math.sin(p.tilt) + oy * Math.cos(p.tilt)
      const a = alpha * (0.3 + 0.7 * (depth * 0.5 + 0.5)) * (0.7 + 0.3 * Math.sin(t * 2 + p.ph))
      ctx.fillStyle = rgba(palette.hi, a)
      ctx.beginPath(); ctx.arc(x, y, p.size * dpr * (0.7 + 0.5 * (depth * 0.5 + 0.5)), 0, TAU); ctx.fill()
    }

    const drawStatic = (cx, cy, R, level, p, dimNow) => {
      ctx.clearRect(0, 0, canvas.width, canvas.height)
      const alpha = (0.55 + 0.45 * level) * dimNow * (p.muted ? 0.5 : 1)
      // The halo must fade to nothing before the canvas edge, or it is cut flat into a visible box.
      const haloR = Math.min(R * 2.1, Math.min(canvas.width, canvas.height) * 0.48)
      const halo = ctx.createRadialGradient(cx, cy, R * 0.4, cx, cy, haloR)
      halo.addColorStop(0, rgba(palette.accent, 0.15 * alpha)); halo.addColorStop(0.55, rgba(palette.accent, 0.04 * alpha)); halo.addColorStop(1, rgba(palette.accent, 0))
      ctx.fillStyle = halo; ctx.fillRect(0, 0, canvas.width, canvas.height)
      const body = ctx.createRadialGradient(cx - R * 0.3, cy - R * 0.35, R * 0.05, cx, cy, R * 1.15)
      body.addColorStop(0, rgba(palette.hi, alpha)); body.addColorStop(0.5, rgba(palette.accent, alpha)); body.addColorStop(1, rgba(palette.deep, alpha))
      ctx.fillStyle = body; ctx.beginPath(); ctx.arc(cx, cy, R, 0, TAU); ctx.fill()
      if (['preparing', 'connecting', 'reconnecting'].includes(p.status)) {
        ctx.strokeStyle = rgba(palette.accent, 0.4); ctx.lineWidth = 2 * dpr
        ctx.beginPath(); ctx.arc(cx, cy, R * 1.3, 0, TAU); ctx.stroke()
      }
      if (p.muted) {
        ctx.lineCap = 'round'
        ctx.strokeStyle = rgba(palette.bg, 0.9); ctx.lineWidth = 8 * dpr
        ctx.beginPath(); ctx.moveTo(cx - R * 0.72, cy - R * 0.72); ctx.lineTo(cx + R * 0.72, cy + R * 0.72); ctx.stroke()
        ctx.strokeStyle = rgba(palette.ink, 0.9); ctx.lineWidth = 2.5 * dpr
        ctx.beginPath(); ctx.moveTo(cx - R * 0.72, cy - R * 0.72); ctx.lineTo(cx + R * 0.72, cy + R * 0.72); ctx.stroke()
      }
    }

    const frame = now => {
      raf = requestAnimationFrame(frame)
      if (!w || !h) { resize(); return }
      const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016); last = now
      const p = live.current
      const lv = (levelsRef && levelsRef.current) || { input: 0, output: 0 }
      const cx = (w * dpr) / 2, cy = (h * dpr) / 2, R = Math.min(w, h) * 0.26 * dpr
      const ended = p.status === 'ended' || p.status === 'error'
      s.dim += ((ended ? 0.5 : 1) - s.dim) * (1 - Math.exp(-dt * 5))
      s.inL += (lv.input - s.inL) * (1 - Math.exp(-dt * (lv.input > s.inL ? 30 : 9)))
      s.outL += (lv.output - s.outL) * (1 - Math.exp(-dt * (lv.output > s.outL ? 30 : 9)))
      s.muted += ((p.muted ? 1 : 0) - s.muted) * (1 - Math.exp(-dt * 9))

      if (reduced) {
        const level = Math.max(s.inL, s.outL)
        const key = `${p.status}|${p.muted}|${Math.round(level * 24)}|${Math.round(s.dim * 20)}|${w}x${h}`
        if (key !== stamp) { stamp = key; drawStatic(cx, cy, R, level, p, s.dim) }
        return
      }

      s.t += dt
      const t = s.t
      const g = GROUPS[p.status] || 'idle'
      KEYS.forEach(k => { s.wt[k] += ((k === g ? 1 : 0) - s.wt[k]) * (1 - Math.exp(-dt * 6)) })
      if (p.pulseKey !== s.pulse) { s.pulse = p.pulseKey; s.snap = 1 }
      s.snap = Math.max(0, s.snap - dt * 2.6)
      s.ripple += dt * (0.24 + s.inL * 0.7)
      const { idle, connecting, listening: lis, thinking: thk, speaking: spk } = s.wt
      const breath = Math.sin(t * 1.15) * 0.5 + 0.5
      const live01 = lis * s.inL + spk * s.outL
      const dim = s.dim * (1 - 0.55 * s.muted)
      const scale = (1 + 0.035 * breath * (idle + 0.4) + lis * s.inL * 0.15 + spk * s.outL * 0.1) * (1 - 0.15 * s.snap * s.snap)
      const r0 = R * scale

      ctx.clearRect(0, 0, canvas.width, canvas.height)

      // halo
      // Keep the halo inside the canvas (see drawStatic) and a little calmer than before.
      const haloR = Math.min(R * 2.3, Math.min(canvas.width, canvas.height) * 0.48)
      const halo = ctx.createRadialGradient(cx, cy, r0 * 0.5, cx, cy, haloR)
      halo.addColorStop(0, rgba(palette.accent, (0.12 + 0.2 * live01 + 0.05 * breath) * dim))
      halo.addColorStop(0.5, rgba(palette.accent, 0.03 * dim)); halo.addColorStop(1, rgba(palette.accent, 0))
      ctx.fillStyle = halo; ctx.fillRect(0, 0, canvas.width, canvas.height)

      // listening ripples swell with the microphone level
      if (lis > 0.01) {
        for (let i = 0; i < 3; i++) {
          const ph = (s.ripple + i / 3) % 1
          ctx.strokeStyle = rgba(palette.hi, Math.pow(1 - ph, 1.6) * lis * (0.16 + s.inL * 0.55) * s.dim)
          ctx.lineWidth = (1.2 + s.inL * 2.6) * dpr
          ctx.beginPath(); ctx.arc(cx, cy, r0 * (1.1 + ph * (0.4 + s.inL * 0.6)), 0, TAU); ctx.stroke()
        }
      }

      // connecting: soft progress arc
      if (connecting > 0.01) {
        ctx.lineCap = 'round'
        ctx.strokeStyle = rgba(palette.accent, 0.14 * connecting); ctx.lineWidth = 2 * dpr
        ctx.beginPath(); ctx.arc(cx, cy, R * 1.34, 0, TAU); ctx.stroke()
        const start = t * 2.7, len = (0.35 + 0.22 * Math.sin(t * 1.6)) * TAU
        ctx.strokeStyle = rgba(palette.hi, 0.9 * connecting); ctx.lineWidth = 2.8 * dpr
        ctx.beginPath(); ctx.arc(cx, cy, R * 1.34, start, start + len); ctx.stroke()
      }

      // thinking: shimmer trail and orbiting particles (back half first)
      if (thk > 0.01) {
        ctx.lineCap = 'round'
        const head = t * 1.9
        ;[[0.9, 0.42], [0.5, 0.82], [0.24, 1.3]].forEach(([a, l]) => {
          ctx.strokeStyle = rgba(palette.hi, a * 0.8 * thk); ctx.lineWidth = 2.2 * dpr
          ctx.beginPath(); ctx.arc(cx, cy, R * 1.17, head - l * Math.PI, head); ctx.stroke()
        })
        particles.forEach(q => particle(q, cx, cy, r0, t, false, 0.8 * thk * s.dim))
      }

      // speaking: flowing echoes of the blob
      if (spk > 0.01) {
        ;[[1.16, 0.9, 0.34], [1.32, 1.8, 0.18]].forEach(([k, ph, a]) => {
          blobPath(cx, cy, r0 * k, 0.04 + s.outL * 0.2, t - ph * 0.25, ph, s.outL)
          ctx.strokeStyle = rgba(palette.accent, a * spk * (0.5 + s.outL)); ctx.lineWidth = 1.6 * dpr; ctx.stroke()
        })
      }

      // core
      const amp = 0.012 + 0.02 * breath * idle + spk * (0.03 + s.outL * 0.2) + lis * s.inL * 0.06 + thk * 0.03 + connecting * 0.015
      blobPath(cx, cy, r0, amp, t, 0, s.outL * spk)
      const hx = cx + (-0.3 + (Math.cos(t * 1.5) * 0.4 + 0.3) * thk) * r0
      const hy = cy + (-0.35 + (Math.sin(t * 1.5) * 0.4 + 0.35) * thk) * r0
      const body = ctx.createRadialGradient(hx, hy, r0 * 0.04, cx, cy, r0 * 1.18)
      body.addColorStop(0, rgba(palette.hi, 1)); body.addColorStop(0.45, rgba(palette.accent, 0.98)); body.addColorStop(1, rgba(palette.deep, 0.98))
      ctx.globalAlpha = dim
      ctx.fillStyle = body; ctx.fill()
      ctx.strokeStyle = rgba(palette.hi, 0.5); ctx.lineWidth = 1.2 * dpr; ctx.stroke()
      ctx.save(); ctx.clip()
      const shade = ctx.createRadialGradient(cx + r0 * 0.4, cy + r0 * 0.5, r0 * 0.1, cx + r0 * 0.4, cy + r0 * 0.5, r0 * 1.15)
      shade.addColorStop(0, rgba(palette.bg, 0)); shade.addColorStop(1, rgba(palette.bg, 0.38))
      ctx.fillStyle = shade; ctx.fillRect(cx - r0 * 2, cy - r0 * 2, r0 * 4, r0 * 4)
      const rim = ctx.createRadialGradient(cx, cy, r0 * 0.78, cx, cy, r0 * 1.02)
      rim.addColorStop(0, rgba(palette.hi, 0)); rim.addColorStop(1, rgba(palette.hi, 0.35))
      ctx.fillStyle = rim; ctx.fillRect(cx - r0 * 2, cy - r0 * 2, r0 * 4, r0 * 4)
      ctx.restore()
      const spec = ctx.createRadialGradient(cx - r0 * 0.36, cy - r0 * 0.46, 0, cx - r0 * 0.36, cy - r0 * 0.46, r0 * 0.5)
      spec.addColorStop(0, rgba(palette.ink, 0.3)); spec.addColorStop(1, rgba(palette.ink, 0))
      ctx.fillStyle = spec; ctx.beginPath(); ctx.arc(cx, cy, r0 * 0.98, 0, TAU); ctx.fill()
      ctx.globalAlpha = 1

      if (thk > 0.01) particles.forEach(q => particle(q, cx, cy, r0, t, true, 0.95 * thk * s.dim))

      // interruption: quick contraction (above) plus a ring that bursts outward
      if (s.snap > 0.01) {
        ctx.strokeStyle = rgba(palette.hi, s.snap * 0.6); ctx.lineWidth = (1 + 3 * s.snap) * dpr
        ctx.beginPath(); ctx.arc(cx, cy, R * (1.08 + (1 - s.snap) * 0.8), 0, TAU); ctx.stroke()
      }

      // muted slash, drawn in as the weight rises
      if (s.muted > 0.02) {
        const k = Math.min(1, s.muted), x1 = cx - R * 0.72, y1 = cy - R * 0.72
        const x2 = x1 + R * 1.44 * k, y2 = y1 + R * 1.44 * k
        ctx.lineCap = 'round'
        ctx.strokeStyle = rgba(palette.bg, 0.92 * k); ctx.lineWidth = 8 * dpr
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke()
        ctx.strokeStyle = rgba(palette.ink, 0.92 * k); ctx.lineWidth = 2.5 * dpr
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke()
      }
    }

    const onVisibility = () => {
      cancelAnimationFrame(raf)
      if (!document.hidden) { last = 0; raf = requestAnimationFrame(frame) }
    }
    document.addEventListener('visibilitychange', onVisibility)
    if (!document.hidden) raf = requestAnimationFrame(frame)
    return () => {
      cancelAnimationFrame(raf)
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('aiden-theme-change', onTheme)
      window.removeEventListener('resize', resize)
      if (observer) observer.disconnect()
      if (reduceQuery && reduceQuery.removeEventListener) reduceQuery.removeEventListener('change', onReduce)
    }
  }, [levelsRef])

  return <canvas ref={canvasRef} className={`lv-canvas ${className}`} aria-hidden="true" />
}
