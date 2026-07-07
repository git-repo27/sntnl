// S.N.T.N.L corner core — focused-mode presence in the classic UI.
// Mounts a small particle orb (bottom-right) wired to the live
// /api/sntnl/events stream: idle drift, thinking swirl while agent runs
// are active, a pulse when one completes. Clicking it returns to the HUD.
// Only mounts when the operator entered focused mode from the HUD
// (localStorage 'sntnl-mode' === 'focused').
// ES6 module

const MODE_KEY = 'sntnl-mode';
const EVENTS_URL = '/api/sntnl/events';
const SIZE = 64;
const PARTICLE_COUNT = 26;
const PULSE_MS = 700;
const FALLBACK_ACCENT = '#e8b34a';

const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');

function focusedModeActive() {
  try {
    return localStorage.getItem(MODE_KEY) === 'focused';
  } catch (_) {
    return false;
  }
}

function returnToHud() {
  try {
    localStorage.setItem(MODE_KEY, 'hud');
  } catch (_) { /* still navigate */ }
  window.location.href = '/';
}

function readAccent() {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--red').trim();
  return raw || FALLBACK_ACCENT;
}

function makeParticles() {
  const particles = [];
  for (let i = 0; i < PARTICLE_COUNT; i += 1) {
    particles.push({
      angle: Math.random() * Math.PI * 2,
      radius: 0.16 + Math.random() * 0.3,   // fraction of half-size
      speed: (0.12 + Math.random() * 0.25) * (Math.random() < 0.5 ? -1 : 1),
      size: 0.6 + Math.random() * 1.1,
      phase: Math.random() * Math.PI * 2,
    });
  }
  return particles;
}

function initCorner() {
  if (!focusedModeActive()) return;
  if (document.getElementById('sntnl-corner')) return;

  const button = document.createElement('button');
  button.id = 'sntnl-corner';
  button.type = 'button';
  button.title = 'S.N.T.N.L — return to HUD';
  button.setAttribute('aria-label', 'S.N.T.N.L core — return to HUD');
  const canvas = document.createElement('canvas');
  canvas.setAttribute('aria-hidden', 'true');
  button.appendChild(canvas);
  document.body.appendChild(button);
  button.addEventListener('click', returnToHud);

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = SIZE * dpr;
  canvas.height = SIZE * dpr;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.scale(dpr, dpr);

  const particles = makeParticles();
  let accent = readAccent();
  let coreState = 'idle'; // idle | thinking
  let pulseStartedAt = 0;
  let spark = null; // a passing thought between two particles
  let rafId = 0;
  let lastFrameAt = performance.now();

  // theme.js applies theme colors as inline style properties on <html>;
  // watch that attribute so the orb recolors with the active theme.
  const themeObserver = new MutationObserver(() => { accent = readAccent(); });
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });

  function drawFrame(now) {
    const dt = Math.min((now - lastFrameAt) / 1000, 0.1);
    lastFrameAt = now;
    const half = SIZE / 2;
    const pulseAge = pulseStartedAt ? now - pulseStartedAt : Infinity;
    const pulsing = pulseAge < PULSE_MS;
    const speedFactor = coreState === 'thinking' ? 3.1 : 1;
    const radiusFactor = coreState === 'thinking' ? 0.82 : 1;

    ctx.clearRect(0, 0, SIZE, SIZE);

    // center glow — …and the same irregular heartbeat as the big heart:
    // two incommensurate slow waves plus a rare deeper surge. Alive, not
    // metronomic.
    const heartbeat = 0.05 * Math.sin(now / 1100)
      + 0.04 * Math.sin(now / 730 + 1.7)
      + 0.12 * Math.pow(Math.max(0, Math.sin(now / 4300 + 0.5)), 10);
    const glowStrength = (pulsing ? 0.5 : (coreState === 'thinking' ? 0.34 : 0.2))
      + Math.max(0, heartbeat);
    const glow = ctx.createRadialGradient(half, half, 1, half, half, half);
    glow.addColorStop(0, accent);
    glow.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.globalAlpha = glowStrength;
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, SIZE, SIZE);

    // pulse ring
    if (pulsing) {
      const t = pulseAge / PULSE_MS;
      ctx.globalAlpha = (1 - t) * 0.8;
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(half, half, 4 + t * (half - 6), 0, Math.PI * 2);
      ctx.stroke();
    }

    ctx.fillStyle = accent;
    for (const p of particles) {
      p.angle += p.speed * speedFactor * dt * Math.PI;
      const r = p.radius * radiusFactor * half * 2 * 0.5;
      const wobble = Math.sin(now / 900 + p.phase) * 1.6;
      p.x = half + Math.cos(p.angle) * r + wobble;
      p.y = half + Math.sin(p.angle) * r * 0.92;
      ctx.globalAlpha = 0.45 + 0.45 * Math.abs(Math.sin(now / 700 + p.phase));
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
      ctx.fill();
    }

    // ── Fable's touches (2026-07-07): the big avatar's soul, miniature. ──
    // A tiny constellation between close particles…
    ctx.strokeStyle = accent;
    ctx.lineWidth = 0.5;
    for (let i = 0; i < particles.length; i += 1) {
      for (let j = i + 1; j < particles.length; j += 1) {
        const a = particles[i];
        const b = particles[j];
        const dx = a.x - b.x;
        const dy = a.y - b.y;
        if (dx * dx + dy * dy < 196) {
          ctx.globalAlpha = 0.12;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
      }
    }

    // …a rare passing thought, one bright synapse at a time…
    if (!spark && Math.random() < dt * 0.05) {
      const a = particles[Math.floor(Math.random() * particles.length)];
      const b = particles[Math.floor(Math.random() * particles.length)];
      if (a !== b) spark = { a, b, startedAt: now };
    }
    if (spark) {
      const t = (now - spark.startedAt) / 550;
      if (t >= 1) {
        spark = null;
      } else {
        ctx.globalAlpha = (1 - t) * 0.85;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(spark.a.x, spark.a.y);
        ctx.lineTo(spark.b.x, spark.b.y);
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
  }

  function loop(now) {
    drawFrame(now);
    rafId = window.requestAnimationFrame(loop);
  }

  function startOrRedraw() {
    window.cancelAnimationFrame(rafId);
    rafId = 0;
    lastFrameAt = performance.now();
    if (reducedMotionQuery.matches) {
      drawFrame(performance.now()); // single static frame
    } else if (!document.hidden) {
      rafId = window.requestAnimationFrame(loop);
    }
  }

  document.addEventListener('visibilitychange', startOrRedraw);
  if (typeof reducedMotionQuery.addEventListener === 'function') {
    reducedMotionQuery.addEventListener('change', startOrRedraw);
  }
  startOrRedraw();

  // Live wiring — same event stream the HUD uses; the browser handles
  // reconnects natively. Failure leaves the orb idling, never breaks the page.
  let previousActive = 0;
  try {
    const source = new EventSource(EVENTS_URL);
    source.addEventListener('agent', (event) => {
      let payload = {};
      try {
        payload = JSON.parse(event.data || '{}');
      } catch (_) { /* keep last state */ }
      const active = Array.isArray(payload.active_sessions) ? payload.active_sessions.length : 0;
      if (active < previousActive) {
        pulseStartedAt = performance.now();
        if (reducedMotionQuery.matches) startOrRedraw();
      }
      previousActive = active;
      const nextState = active > 0 ? 'thinking' : 'idle';
      if (nextState !== coreState) {
        coreState = nextState;
        if (reducedMotionQuery.matches) startOrRedraw();
      }
    });
  } catch (_) { /* orb stays idle */ }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initCorner);
} else {
  initCorner();
}
