/* =====================================================================
   Aiden overlay glow: WebGL edge light + master clock.

   AidenGlow.create({ canvas, fallback, extras, onEnd, onLeft }) returns a
   controller. Everything on screen is a pure function of the master clock T
   (ms since the mode started), so it is deterministic and seekable.

   Modes
     startup  cinematic entrance (~4.8 s, dims the desktop, ends with a blur-out)
     voice    voice summon (~1.1 s, no dim, swell makes one pass, then a
              breathing edge aura whose colour/pulse follow the voice state)

   requestAnimationFrame only runs while an animation is live. When the
   overlay is idle (or the document is hidden) there is no rAF and no GPU use.
   ===================================================================== */
;(() => {
  'use strict'

  /* ---------------------------------------------------------------
     TUNING: everything you are likely to want to tweak lives here
     --------------------------------------------------------------- */
  const PALETTES = {
    // c0 base (deep), c1 mid, c2 hot, c3 white-hot, tint = desktop dim colour
    blue:   { c0: [0.10, 0.025, 0.30], c1: [0.08, 0.30, 1.00], c2: [0.28, 0.84, 1.00], c3: [0.86, 0.97, 1.00], tint: [0.004, 0.008, 0.03], css: ['#2a0a61', '#1a52ff', '#4cd9ff', '#dff7ff'] },
    ember:  { c0: [0.32, 0.015, 0.0],  c1: [0.92, 0.20, 0.02], c2: [1.00, 0.58, 0.10], c3: [1.00, 0.93, 0.62], tint: [0.03, 0.002, 0.0],    css: ['#520400', '#eb3305', '#ff941a', '#ffed9e'] },
    violet: { c0: [0.16, 0.03, 0.34],  c1: [0.36, 0.22, 1.00], c2: [0.62, 0.56, 1.00], c3: [0.92, 0.90, 1.00], tint: [0.012, 0.006, 0.03], css: ['#290857', '#5c38ff', '#9e8fff', '#ebe6ff'] },
    aqua:   { c0: [0.00, 0.20, 0.30],  c1: [0.00, 0.62, 0.96], c2: [0.22, 0.96, 0.90], c3: [0.88, 1.00, 0.97], tint: [0.003, 0.012, 0.03], css: ['#00334d', '#009ef5', '#38f5e6', '#e0fff7'] },
    // Phoenix-only palettes (the Blue ones above are untouched)
    smoulder: { c0: [0.24, 0.00, 0.05], c1: [0.80, 0.06, 0.20], c2: [1.00, 0.40, 0.42], c3: [1.00, 0.86, 0.80], tint: [0.025, 0.00, 0.006], css: ['#3d000d', '#cc0f33', '#ff666b', '#ffdbcc'] },
    gold:     { c0: [0.36, 0.10, 0.00], c1: [1.00, 0.50, 0.04], c2: [1.00, 0.80, 0.24], c3: [1.00, 0.97, 0.84], tint: [0.03, 0.012, 0.00],  css: ['#5c1a00', '#ff800a', '#ffcc3d', '#fff7d6'] },
  }

  // Voice state -> glow character. period = breathing period (ms), amp = breathing
  // depth, mul = overall energy, settle = how far light stays poured in once settled.
  const STATE_STYLE = {
    listening: { palette: 'blue',   mul: 1.00, period: 3600, amp: 0.14, settle: 0.62 },
    thinking:  { palette: 'violet', mul: 0.90, period: 4500, amp: 0.09, settle: 0.58 },
    replying:  { palette: 'aqua',   mul: 1.14, period: 2600, amp: 0.20, settle: 0.70 },
  }

  // Theme -> which palette each voice state (and the startup entrance) uses.
  // Blue is exactly what STATE_STYLE / the startup entrance always used.
  const THEME_GLOW = {
    blue:    { startup: 'blue',  listening: 'blue',     thinking: 'violet',   replying: 'aqua' },
    phoenix: { startup: 'ember', listening: 'ember',    thinking: 'smoulder', replying: 'gold' },
  }

  const TUNING = {
    RENDER_SCALE: 0.5,     // all soft light: half-res + bilinear upscale is invisible
    MAX_DPR: 1.5,
    DUR: { startup: 4800, voice: 1100 },
    LEAVE_MS: 750,         // graceful exit; overlay.js waits for onLeft before hiding the window
    LEAVE_MS_REDUCED: 160,
    CANCEL_LEAVE_MS: 320,  // quick re-activation reverses the exit over this long
    RETARGET_MS: 380,      // colour / energy easing when the voice state changes
    YIELD_MS: 450,         // startup entrance -> voice summon cross-fade
    CLAMP_PREMUL: true,    // keep rgb <= alpha so the premultiplied surface is always valid
    START_ANGLE: -Math.PI / 2,
  }

  /* ---------------- tiny math helpers ---------------- */
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x))
  const lin = (t, a, b) => clamp((t - a) / (b - a))
  const sstep = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t) }
  const outCubic = (t) => 1 - Math.pow(1 - t, 3)
  const inOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)
  const lerp = (a, b, t) => a + (b - a) * t
  const lerp3 = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)]
  const LETTERS = 5

  /* ---------------------------------------------------------------
     Shader (identical light model to the approved prototype)
     --------------------------------------------------------------- */
  const VS = 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}'
  const FS = `
precision highp float;
${TUNING.CLAMP_PREMUL ? '#define PREMUL_CLAMP' : ''}
uniform vec2  uRes;
uniform float uFlow;     // noise time (s)
uniform float uGlow;     // overall light energy
uniform float uReach;    // how far the light has poured in (0..1+)
uniform float uSwAng;    // angle of the travelling swell (rad, around centre)
uniform float uSwAmp;    // swell strength
uniform float uBase;     // settled (non-swell) edge light
uniform float uTravel;   // radians the swell has travelled from its start
uniform float uStartAng; // where the swell started
uniform float uDim;      // desktop dim (alpha)
uniform float uGrainT;
uniform vec3  uC0,uC1,uC2,uC3,uTint;

float hash(vec2 p){ p = fract(p*vec2(123.34,456.21)); p += dot(p,p+45.32); return fract(p.x*p.y); }
float vnoise(vec2 p){
  vec2 i=floor(p), f=fract(p); vec2 u=f*f*(3.-2.*f);
  float a=hash(i), b=hash(i+vec2(1,0)), c=hash(i+vec2(0,1)), d=hash(i+vec2(1,1));
  return mix(mix(a,b,u.x),mix(c,d,u.x),u.y);
}
float fbm(vec2 p){
  float s=0., a=.5; mat2 m=mat2(1.6,1.2,-1.2,1.6);
  for(int i=0;i<4;i++){ s+=a*vnoise(p); p=m*p+7.1; a*=.5; }
  return s/.9375;
}
// smooth (log-sum-exp) minimum: no seam where two edges meet
float smin4(vec4 d, float k){
  vec4 e = exp(-d/k);
  return -k*log(e.x+e.y+e.z+e.w);
}
const float PI = 3.14159265, TAU = 6.2831853;

void main(){
  vec2 p = gl_FragCoord.xy/uRes;
  float asp = uRes.x/uRes.y;
  vec2 q = (p-.5)*vec2(asp,1.);
  float t = uFlow;

  // ---- domain-warped fbm: organic, slowly flowing density ----
  vec2 w = vec2(fbm(q*1.15 + vec2(0.,  t*.06)),
                fbm(q*1.15 + vec2(5.2,1.3) - vec2(t*.05,0.)));
  float n  = fbm(q*1.6 + (w-.5)*2.6 + vec2(t*.035,-t*.02));      // fine flow
  float n2 = fbm(q*.6  + (w-.5)*1.2 - vec2(t*.015,t*.012) + 3.7); // big lobes / dark swaths

  // ---- travelling swell, by angle around the centre (square-normalised) ----
  float ang = atan(q.y, q.x/asp);
  float da  = abs(mod(ang-uSwAng+PI, TAU)-PI);
  float da2 = abs(mod(ang-uSwAng,    TAU)-PI);           // opposite side, weaker
  float sw  = exp(-da*da /(2.*.52*.52));
  float sw2 = exp(-da2*da2/(2.*.60*.60));
  float swell = uSwAmp*(sw + .38*sw2*smoothstep(1.2, 3.4, uTravel));
  // light left behind by the swell: it pours in along the path it has taken
  float rel = mod(uStartAng - ang, TAU);
  float trail = smoothstep(uTravel + .35, uTravel - .9, rel);
  trail = max(trail, smoothstep(TAU - 1.1, TAU, rel) * smoothstep(0., .6, uTravel)); // soft start, no seam
  trail = max(trail, smoothstep(TAU*.92, TAU*1.05, uTravel));
  float baseE = uBase*mix(.18, 1., trail);

  // ---- light poured in from beyond each edge ----
  vec4 d = vec4(p.x*asp, (1.-p.x)*asp, p.y, 1.-p.y);      // l r b t, in height units
  float base = max(.0006, .058*uReach);
  float wv = base*mix(.45,1.6,n)*mix(.7,1.25,n2)*(1.+.95*swell);
  vec4 wE = wv*vec4(1., 1., 1.35, .92);                     // bottom pours deepest
  vec4 e  = exp(-d/wE);
  // screen-combine the four edges: corners brighten softly, never seam
  float L = 1. - (1.-.92*e.x)*(1.-.92*e.y)*(1.-.92*e.z)*(1.-.92*e.w);
  L *= mix(.14, 1.42, smoothstep(.22,.78,n2));

  float dSoft  = smin4(d, .045);
  float dSharp = smin4(d, .006);
  float haze = exp(-max(dSoft,0.)/(.20*uReach+.002)) * mix(.10,.34,n2);
  float rim  = exp(-max(dSharp,0.)/ (.0045+.004*swell)) * mix(.55,1.,n);

  float E = uGlow*( L*(baseE + .95*swell) + haze*(baseE + .6*swell) + rim*(.7*baseE*smoothstep(.3,.8,n2) + 1.0*swell) );

  // ---- colour ramp: deep base -> mid -> hot -> white-hot ----
  vec3 col = uC0*smoothstep(.05,.5,E);
  col += (uC1-uC0)*smoothstep(.30,.88,E);
  col += (uC2-uC1)*smoothstep(.78,1.30,E);
  col += (uC3-uC2)*smoothstep(1.22,1.95,E);
  col *= smoothstep(.02,.22,E) * .96;

  // ---- dim the desktop; slightly darker toward centre (vignette) ----
  float cv = 1. - .12*smoothstep(.75,.0,length(q*vec2(.8,1.)));
  float dimA = uDim*(.94 + .06*(1.-cv)) ;
  vec3 rgb = col + uTint*dimA;
  float lum = max(col.r,max(col.g,col.b));
  float a = clamp(dimA + lum*.78, 0., 1.);

  // ---- grain / dither (kills 8-bit banding in the long falloff) ----
  float g = hash(gl_FragCoord.xy + fract(uGrainT)*97.) - .5;
  rgb += g*(2.6/255.)*step(.002,a);
  a   += g*(1.2/255.)*step(.002,a);
  a = clamp(a,0.,1.);
  rgb = max(rgb,0.);
#ifdef PREMUL_CLAMP
  rgb = min(rgb, vec3(a));
#endif
  gl_FragColor = vec4(rgb, a);
}`

  const UNIFORMS = ['uRes', 'uBase', 'uTravel', 'uStartAng', 'uFlow', 'uGlow', 'uReach', 'uSwAng', 'uSwAmp', 'uDim', 'uGrainT', 'uC0', 'uC1', 'uC2', 'uC3', 'uTint']

  /* ---------------------------------------------------------------
     Timelines -> state S.  All times in ms.
     --------------------------------------------------------------- */
  function startupState(T) {
    const S = { rm: false }
    S.dim = 0.66 * outCubic(lin(T, 0, 650)) * (1 - inOut(lin(T, 3900, 4750)))
    const pin = outCubic(lin(T, 250, 1500))
    const pout = inOut(lin(T, 3550, 4500))
    S.reach = lerp(0.04, 1.0, pin) * lerp(1, 1.3, sstep(1800, 3000, T)) * (1 - 0.75 * pout)
    const u = lin(T, 380, 3400)
    S.travel = Math.PI * 2 * 1.08 * (1 - Math.pow(1 - u, 2.2)) // fast, then decelerating
    S.swAng = TUNING.START_ANGLE - S.travel - Math.max(0, T - 2900) * 0.00015
    S.base = lerp(0.12, 0.44, sstep(400, 2800, T))
    S.swAmp = sstep(350, 900, T) * lerp(1.0, 0.5, sstep(1800, 3300, T))
    const breath = 1 + 0.09 * Math.sin(((T - 2900) / 1000) * 2 * Math.PI / 3.0) * sstep(2600, 3200, T)
    S.glow = pin * (1 - pout) * breath
    S.flow = T / 1000
    const eIn = lin(T, 850, 1750), eOut = lin(T, 3950, 4650)
    S.embOp = outCubic(eIn) * (1 - eOut)
    S.embBlur = 26 * (1 - (1 - Math.pow(1 - eIn, 4))) + 22 * inOut(eOut)
    S.embBright = 1 + 2.2 * (1 - outCubic(lin(T, 900, 2000)))
    S.embY = 8 * (1 - outCubic(eIn))
    S.halo = sstep(950, 1350, T) * lerp(1, 0.38, sstep(1250, 2400, T)) * (1 - eOut)
    S.letters = []
    for (let i = 0; i < LETTERS; i += 1) {
      const l = lin(T, 1450 + i * 75, 1450 + i * 75 + 560)
      S.letters.push({ op: outCubic(l) * (1 - eOut), blur: 14 * (1 - (1 - Math.pow(1 - l, 4))) + 16 * inOut(eOut), y: 7 * (1 - outCubic(l)) })
    }
    const st = lin(T, 2250, 2800)
    S.status = { op: outCubic(st) * 0.9 * (1 - lin(T, 3800, 4300)), blur: 8 * (1 - outCubic(st)) + 10 * lin(T, 3800, 4300) }
    S.filGrowT = T - 1050
    S.filDisStart = 2350
    S.filDisDur = 1300
    S.filDisT = T - S.filDisStart
    S.filDis = clamp(S.filDisT / S.filDisDur)
    S.filFade = 1 - lin(T, 3900, 4400)
    return S
  }

  // st: { mul, amp, settle, phase } - phase is the accumulated breathing angle (rad)
  function voiceState(T, st) {
    const S = { rm: false }
    S.dim = 0
    const pin = outCubic(lin(T, 0, 420))
    S.reach = lerp(0.05, 1.0, pin) * lerp(1, st.settle, sstep(500, 1300, T))
    const u = lin(T, 0, 1050)
    S.travel = Math.PI * 2 * 1.04 * (1 - Math.pow(1 - u, 2.2))
    S.swAng = TUNING.START_ANGLE - S.travel - (T > 1050 ? (T - 1050) * 0.00012 : 0)
    S.base = lerp(0.15, 0.5, sstep(100, 1100, T))
    S.swAmp = sstep(0, 180, T) * lerp(1.0, 0.22, sstep(500, 1300, T))
    const breath = 1 + st.amp * Math.sin(st.phase) * sstep(1000, 1600, T)
    S.glow = pin * lerp(1.05, 0.72, sstep(600, 1300, T)) * breath * st.mul
    S.flow = T / 1000
    return S
  }

  // reduced motion: no travel, no flow, no blur, a calm static glow
  function reduceState(S, mode, T, st) {
    S.rm = true
    S.swAmp = 0
    S.flow = 7.0
    S.travel = 7
    S.base = 0.5
    S.embBlur = 0; S.embBright = 1; S.embY = 0
    if (S.letters) S.letters.forEach((l) => { l.blur = 0; l.y = 0 })
    if (S.status) S.status.blur = 0
    if (mode === 'voice') {
      S.glow = outCubic(lin(T, 0, 600)) * 0.7 * st.mul
      S.reach = lerp(0.05, 1.0, outCubic(lin(T, 0, 500))) * st.settle
    }
    return S
  }

  /* ---------------------------------------------------------------
     Controller
     --------------------------------------------------------------- */
  function create(opts) {
    const canvas = opts.canvas
    const fallbackEl = opts.fallback || null
    const extras = opts.extras || null
    const qs = new URLSearchParams(location.search)
    const rmQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null
    const isRM = () => qs.get('reduced') === '1' || Boolean(rmQuery && rmQuery.matches)
    const forcedPalette = PALETTES[qs.get('palette')] ? qs.get('palette') : null
    let theme = THEME_GLOW[opts.theme] ? opts.theme : 'blue'

    // palette for a state key ('startup' | 'listening' | 'thinking' | 'replying')
    function palFor(key) {
      return PALETTES[forcedPalette || THEME_GLOW[theme][key]]
    }

    let gl = null
    let prog = null
    let U = {}
    let glOk = false
    let lost = false

    let mode = null          // 'startup' | 'voice' | null
    let running = false
    let rafId = 0
    let last = 0             // previous frame timestamp, 0 = none yet
    let startPending = false // clock starts on the first frame after play()
    let T = 0
    let leaving = false
    let leaveK = 0           // 0..1 exit progress
    let ghost = null         // startup entrance being cross-faded out: { T0, age }
    let paused = false       // seek() holds the clock
    let visual = 'listening'
    let cw = 0, ch = 0

    const cur = {
      pal: clonePalette(palFor('listening')),
      mul: STATE_STYLE.listening.mul, period: STATE_STYLE.listening.period,
      amp: STATE_STYLE.listening.amp, settle: STATE_STYLE.listening.settle, phase: 0,
    }

    function clonePalette(p) {
      return { c0: p.c0.slice(), c1: p.c1.slice(), c2: p.c2.slice(), c3: p.c3.slice(), tint: p.tint.slice(), css: p.css }
    }

    /* ---------- WebGL setup (re-runnable after context restore) ---------- */
    function compile(type, src) {
      const s = gl.createShader(type)
      gl.shaderSource(s, src)
      gl.compileShader(s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
        const log = gl.getShaderInfoLog(s)
        gl.deleteShader(s)
        throw new Error(`shader compile failed: ${log}`)
      }
      return s
    }

    function initGL() {
      glOk = false
      try {
        if (qs.get('nogl') === '1') throw new Error('disabled by ?nogl=1 (test switch)')
        gl = canvas.getContext('webgl', {
          alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false,
          preserveDrawingBuffer: false, powerPreference: 'low-power',
        })
        if (!gl || gl.isContextLost()) return false
        prog = gl.createProgram()
        gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS))
        gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS))
        gl.linkProgram(prog)
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(`link failed: ${gl.getProgramInfoLog(prog)}`)
        gl.useProgram(prog)
        const buf = gl.createBuffer()
        gl.bindBuffer(gl.ARRAY_BUFFER, buf)
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
        const aLoc = gl.getAttribLocation(prog, 'a')
        gl.enableVertexAttribArray(aLoc)
        gl.vertexAttribPointer(aLoc, 2, gl.FLOAT, false, 0, 0)
        U = {}
        UNIFORMS.forEach((n) => { U[n] = gl.getUniformLocation(prog, n) })
        gl.clearColor(0, 0, 0, 0)
        glOk = true
      } catch (err) {
        console.warn('[aiden-glow] WebGL unavailable, using CSS fallback:', err && err.message ? err.message : err)
        glOk = false
      }
      return glOk
    }

    canvas.addEventListener('webglcontextlost', (e) => {
      e.preventDefault()
      lost = true
      glOk = false
      if (running) draw()
    })
    canvas.addEventListener('webglcontextrestored', () => {
      lost = false
      initGL()
      sizeCanvas(true)
      if (running) { draw(); schedule() }
    })

    initGL()

    function sizeCanvas(force) {
      const dpr = Math.min(window.devicePixelRatio || 1, TUNING.MAX_DPR)
      const w = Math.max(2, Math.round(window.innerWidth * dpr * TUNING.RENDER_SCALE))
      const h = Math.max(2, Math.round(window.innerHeight * dpr * TUNING.RENDER_SCALE))
      if (force || w !== cw || h !== ch) {
        cw = w; ch = h
        canvas.width = w
        canvas.height = h
      }
      if (extras && extras.resize) extras.resize(window.innerWidth, window.innerHeight, dpr)
    }

    /* ---------- state for the current instant ---------- */
    function currentStyle() {
      return { mul: cur.mul, amp: cur.amp, settle: cur.settle, phase: cur.phase }
    }

    function computeState() {
      const rm = isRM()
      const st = currentStyle()
      let S
      let P = cur.pal
      let ex = null // { S, T, P, fade } for the extras layer

      if (mode === 'startup') {
        P = clonePalette(palFor('startup'))
        S = startupState(T)
        if (rm) S = reduceState(S, 'startup', T, st)
        ex = { S, T, P, fade: 1 }
      } else {
        S = voiceState(T, st)
        if (rm) S = reduceState(S, 'voice', T, st)
        if (ghost) {
          const y = sstep(0, TUNING.YIELD_MS, ghost.age)
          const gT = ghost.T0 + ghost.age
          const G = rm ? reduceState(startupState(gT), 'startup', gT, st) : startupState(gT)
          S.glow = lerp(G.glow, S.glow, y)
          S.reach = lerp(G.reach, S.reach, y)
          S.base = lerp(G.base, S.base, y)
          S.swAmp = lerp(G.swAmp, S.swAmp, y)
          S.dim = lerp(G.dim, 0, y)
          ex = { S: G, T: gT, P: clonePalette(palFor('startup')), fade: 1 - y }
        }
      }
      return { S, P, ex, rm }
    }

    /* ---------- drawing ---------- */
    function drawGL(S, P, lv, TT) {
      gl.viewport(0, 0, canvas.width, canvas.height)
      gl.uniform2f(U.uRes, canvas.width, canvas.height)
      gl.uniform1f(U.uFlow, S.flow)
      gl.uniform1f(U.uGlow, S.glow * lv)
      gl.uniform1f(U.uReach, Math.max(S.reach, 0.001))
      gl.uniform1f(U.uSwAng, S.swAng)
      gl.uniform1f(U.uSwAmp, S.swAmp)
      gl.uniform1f(U.uBase, S.base)
      gl.uniform1f(U.uTravel, S.travel)
      gl.uniform1f(U.uStartAng, TUNING.START_ANGLE)
      gl.uniform1f(U.uDim, S.dim * lv)
      gl.uniform1f(U.uGrainT, TT * 0.001)
      gl.uniform3fv(U.uC0, P.c0)
      gl.uniform3fv(U.uC1, P.c1)
      gl.uniform3fv(U.uC2, P.c2)
      gl.uniform3fv(U.uC3, P.c3)
      gl.uniform3fv(U.uTint, P.tint)
      gl.clear(gl.COLOR_BUFFER_BIT)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    }

    function rgb255(c) { return `${(c[0] * 255) | 0}, ${(c[1] * 255) | 0}, ${(c[2] * 255) | 0}` }

    function drawFallback(S, P, lv) {
      if (!fallbackEl) return
      const k = clamp(S.glow * lv * 0.85, 0, 1)
      fallbackEl.style.setProperty('--fb-c1', rgb255(P.c1))
      fallbackEl.style.setProperty('--fb-c2', rgb255(P.c2))
      fallbackEl.style.opacity = k.toFixed(3)
      fallbackEl.style.display = 'block'
    }

    function draw() {
      const { S, P, ex } = computeState()
      const lv = 1 - inOut(leaveK)
      if (glOk && !lost) {
        if (fallbackEl) fallbackEl.style.display = 'none'
        drawGL(S, P, lv, T)
      } else {
        drawFallback(S, P, lv)
      }
      if (extras) {
        if (ex) extras.draw(ex.T, ex.S, ex.P, lv * ex.fade, leaveK)
        else extras.clear()
      }
    }

    function clearOutput() {
      if (glOk && !lost) { gl.clear(gl.COLOR_BUFFER_BIT) }
      if (fallbackEl) { fallbackEl.style.display = 'none'; fallbackEl.style.opacity = '0' }
      if (extras) extras.clear()
    }

    /* ---------- loop ---------- */
    function schedule() {
      if (rafId || !running || paused || document.hidden) return
      rafId = requestAnimationFrame(tick)
    }

    function easeStyle(dt) {
      const target = STATE_STYLE[visual] || STATE_STYLE.listening
      const tp = palFor(visual in STATE_STYLE ? visual : 'listening')
      const k = isRM() ? 1 : 1 - Math.exp(-dt / (TUNING.RETARGET_MS / 3))
      cur.pal.c0 = lerp3(cur.pal.c0, tp.c0, k)
      cur.pal.c1 = lerp3(cur.pal.c1, tp.c1, k)
      cur.pal.c2 = lerp3(cur.pal.c2, tp.c2, k)
      cur.pal.c3 = lerp3(cur.pal.c3, tp.c3, k)
      cur.pal.tint = lerp3(cur.pal.tint, tp.tint, k)
      cur.pal.css = tp.css
      cur.mul = lerp(cur.mul, target.mul, k)
      cur.amp = lerp(cur.amp, target.amp, k)
      cur.settle = lerp(cur.settle, target.settle, k)
      cur.period = lerp(cur.period, target.period, k)
      cur.phase += (dt / cur.period) * Math.PI * 2
    }

    function converging() {
      const target = STATE_STYLE[visual] || STATE_STYLE.listening
      const tp = palFor(visual in STATE_STYLE ? visual : 'listening')
      return Math.abs(cur.pal.c1[0] - tp.c1[0]) + Math.abs(cur.pal.c1[1] - tp.c1[1]) + Math.abs(cur.pal.c1[2] - tp.c1[2]) > 0.004 ||
        Math.abs(cur.mul - target.mul) > 0.003
    }

    function tick(now) {
      rafId = 0
      if (!running || paused) return
      const raw = last ? now - last : 0
      const dt = clamp(raw, 0, 100)
      last = now

      if (startPending) { startPending = false; T = 0 } else { T += raw }
      if (ghost) { ghost.age += raw; if (ghost.age >= TUNING.YIELD_MS) ghost = null }
      if (leaving || leaveK > 0) {
        const ms = isRM() ? TUNING.LEAVE_MS_REDUCED : TUNING.LEAVE_MS
        leaveK = clamp(leaveK + (leaving ? raw / ms : -raw / TUNING.CANCEL_LEAVE_MS))
      }
      easeStyle(dt)

      if (leaving && leaveK >= 1) return finish('left')
      if (mode === 'startup' && !leaving && T >= TUNING.DUR.startup) return finish('end')

      draw()

      const rm = isRM()
      const settledStatic = rm && mode === 'voice' && T > 700 && !leaving && leaveK === 0 && !ghost && !converging()
      if (settledStatic) last = 0 // loop idles; the next restart must not see a huge frame delta
      else schedule()
    }

    function finish(kind) {
      const m = mode
      running = false
      mode = null
      leaving = false
      leaveK = 0
      ghost = null
      last = 0
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0 }
      clearOutput()
      if (kind === 'end' && opts.onEnd) opts.onEnd(m)
      if (kind === 'left' && opts.onLeft) opts.onLeft(m)
    }

    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0 }
        last = 0
      } else if (running) {
        last = 0
        schedule()
      }
    })

    window.addEventListener('resize', () => {
      sizeCanvas(false)
      if (running && (paused || !rafId)) draw()
    })

    /* ---------- public API ---------- */
    function begin(m) {
      mode = m
      T = 0
      leaving = false
      leaveK = 0
      ghost = null
      last = 0
      startPending = true
      running = true
      sizeCanvas(false)
      schedule()
    }

    // Returns what happened: 'new' | 'yield' (startup cut into voice) | 'reverse' (exit cancelled)
    // | 'restart' (exit was nearly done, summon afresh) | false (nothing to do)
    function play(m) {
      if (m !== 'startup' && m !== 'voice') return false
      if (!running) { begin(m); return 'new' }
      if (m === 'voice') {
        if (mode === 'startup' && !leaving) {
          // a real voice session cuts the cinematic: cross-fade into the summon
          ghost = { T0: T, age: 0 }
          mode = 'voice'
          T = 0
          startPending = false
          schedule()
          return 'yield'
        }
        if (leaving) {
          if (leaveK > 0.92) { begin('voice'); return 'restart' } // practically gone: summon afresh
          leaving = false                                         // otherwise just reverse the exit
          schedule()
          return 'reverse'
        }
      }
      return false
    }

    function leave() {
      if (!running || leaving) return
      leaving = true
      schedule()
    }

    function setVisual(name) {
      if (!STATE_STYLE[name]) return
      visual = name
      if (isRM()) {
        easeStyle(0)
        if (running && !rafId) draw()
      } else if (running) {
        schedule()
      }
    }

    // live theme change: retarget the palette (snap when nothing is animating)
    function setTheme(name) {
      if (!THEME_GLOW[name] || name === theme) return
      theme = name
      if (!running) {
        Object.assign(cur.pal, clonePalette(palFor(visual)))
      } else if (isRM()) {
        easeStyle(0)
        if (!rafId) draw()
      } else {
        schedule()
      }
    }

    function stop() { if (running) finish('stop') }

    // deterministic debug hook: render at master time ms
    function seek(ms, o = {}) {
      paused = true
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0 }
      if (o.mode && !running) { mode = o.mode; running = true }
      if (o.mode) mode = o.mode
      if (o.visual) visual = o.visual
      T = ms
      leaving = false
      leaveK = o.leave == null ? 0 : o.leave
      cur.phase = ((ms - 1100) / (STATE_STYLE[visual] || STATE_STYLE.listening).period) * Math.PI * 2
      easeStyle(0)
      const t = STATE_STYLE[visual]
      const tp = palFor(visual)
      Object.assign(cur.pal, clonePalette(tp))
      cur.mul = t.mul; cur.amp = t.amp; cur.settle = t.settle; cur.period = t.period
      cur.phase = ((ms - 1100) / t.period) * Math.PI * 2
      sizeCanvas(false)
      draw()
      return { mode, T }
    }
    function resume() { paused = false; last = 0; startPending = false; schedule() }

    sizeCanvas(true)

    return {
      play, leave, stop, setVisual, setTheme, seek, resume,
      get running() { return running },
      get mode() { return mode },
      get leaving() { return leaving },
      get rafActive() { return rafId !== 0 },
      get usingWebGL() { return glOk && !lost },
      get T() { return T },
      durations: TUNING.DUR,
      leaveMs: () => (isRM() ? TUNING.LEAVE_MS_REDUCED : TUNING.LEAVE_MS),
    }
  }

  window.AidenGlow = { create, PALETTES, STATE_STYLE, THEME_GLOW, TUNING }
})()
