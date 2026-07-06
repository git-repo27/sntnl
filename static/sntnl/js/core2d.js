// 2D-canvas fallback core — used when WebGL is unavailable (headless
// browsers, privacy-hardened profiles with webgl.disabled, missing GPU).
// Software-projects a rotating point sphere and mirrors the WebGL core's
// public surface: setCoreState / pulse / setAccentFromCSS / destroyCore.
// ES6 module

const MAX_DPR = 2;
const PARTICLES = 260;
const PULSE_MS = 600;
const BLEND_RATE = 2.2; // param lerp per second toward the target state
const FALLBACK_ACCENT = '#e8b34a';

// Per-state motion parameters: rotation speed (rad/s), cloud radius scale,
// per-particle jitter amplitude.
const STATE_PARAMS = Object.freeze({
  idle: { speed: 0.05, radius: 1, jitter: 0 },
  listening: { speed: 0.09, radius: 0.85, jitter: 0 },
  thinking: { speed: 0.22, radius: 0.95, jitter: 0.035 },
  executing: { speed: 0.3, radius: 0.72, jitter: 0.015 }
});

function buildCloud(count) {
  const points = [];
  // Fibonacci sphere for an even constellation.
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i += 1) {
    const y = 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = golden * i;
    points.push({
      x: Math.cos(theta) * r,
      y,
      z: Math.sin(theta) * r,
      size: 0.7 + Math.random() * 1.3,
      phase: Math.random() * Math.PI * 2
    });
  }
  return points;
}

function readAccent() {
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  return accent || FALLBACK_ACCENT;
}

export function create2DCore(canvas) {
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    throw new Error('2D canvas context unavailable.');
  }

  const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
  let width = 0;
  let height = 0;
  let accent = readAccent();
  let stateName = 'idle';
  let params = { ...STATE_PARAMS.idle };
  let rotation = 0;
  let pulseStartedAt = 0;
  let rafId = 0;
  let lastFrameAt = 0;
  let reducedMotion = false;
  let disposed = false;
  let audioLevel = 0;
  let audioShown = 0;

  const cloud = buildCloud(PARTICLES);

  function measure() {
    const rect = canvas.getBoundingClientRect();
    width = Math.max(2, Math.floor(rect.width || 640));
    height = Math.max(2, Math.floor(rect.height || 640));
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function drawFrame(now, dt) {
    const target = STATE_PARAMS[stateName] || STATE_PARAMS.idle;
    const k = Math.min(1, BLEND_RATE * dt);
    params.speed += (target.speed - params.speed) * k;
    params.radius += (target.radius - params.radius) * k;
    params.jitter += (target.jitter - params.jitter) * k;

    rotation += params.speed * dt;

    const cx = width / 2;
    const cy = height / 2;
    // Amplitude-only audio reactivity in the software core: swell the cloud
    // with live sound (fast attack, slow release), nothing per-particle.
    audioShown += (audioLevel - audioShown) * (audioLevel > audioShown ? 0.5 : 0.12);
    const base = Math.min(width, height) * 0.3 * params.radius * (1 + 0.12 * audioShown);
    const pulseAge = pulseStartedAt ? now - pulseStartedAt : Infinity;
    const pulsing = pulseAge < PULSE_MS;

    ctx.clearRect(0, 0, width, height);

    // center glow
    const glow = ctx.createRadialGradient(cx, cy, 1, cx, cy, base * 1.5);
    glow.addColorStop(0, accent);
    glow.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.globalAlpha = pulsing ? 0.3 : 0.16;
    ctx.fillStyle = glow;
    ctx.fillRect(cx - base * 1.5, cy - base * 1.5, base * 3, base * 3);

    if (pulsing) {
      const t = pulseAge / PULSE_MS;
      ctx.globalAlpha = (1 - t) * 0.7;
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, base * (0.4 + t * 1.1), 0, Math.PI * 2);
      ctx.stroke();
    }

    const sinY = Math.sin(rotation);
    const cosY = Math.cos(rotation);
    const tilt = 0.35;
    const sinX = Math.sin(tilt);
    const cosX = Math.cos(tilt);

    ctx.fillStyle = accent;
    for (const p of cloud) {
      const jx = params.jitter ? Math.sin(now / 130 + p.phase) * params.jitter : 0;
      const jy = params.jitter ? Math.cos(now / 150 + p.phase) * params.jitter : 0;
      // rotate around Y, then tilt around X
      const x1 = (p.x + jx) * cosY + p.z * sinY;
      const z1 = p.z * cosY - (p.x + jx) * sinY;
      const y1 = (p.y + jy) * cosX - z1 * sinX;
      const z2 = z1 * cosX + (p.y + jy) * sinX;
      // simple perspective
      const scale = 2.4 / (2.4 - z2 * 0.9);
      const sx = cx + x1 * base * scale;
      const sy = cy + y1 * base * scale;
      const depthAlpha = 0.2 + 0.65 * ((z2 + 1) / 2);
      ctx.globalAlpha = depthAlpha * (0.65 + 0.35 * Math.sin(now / 800 + p.phase));
      ctx.beginPath();
      ctx.arc(sx, sy, p.size * scale, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  function loop(now) {
    if (disposed) {
      return;
    }
    const dt = lastFrameAt ? Math.min((now - lastFrameAt) / 1000, 0.1) : 0.016;
    lastFrameAt = now;
    drawFrame(now, dt);
    rafId = window.requestAnimationFrame(loop);
  }

  function stopLoop() {
    window.cancelAnimationFrame(rafId);
    rafId = 0;
    lastFrameAt = 0;
  }

  function startOrRedraw() {
    if (disposed) {
      return;
    }
    stopLoop();
    if (reducedMotion) {
      drawFrame(performance.now(), 0.016); // single static frame
    } else if (!document.hidden) {
      rafId = window.requestAnimationFrame(loop);
    }
  }

  function onVisibility() {
    startOrRedraw();
  }

  function onResize() {
    measure();
    if (reducedMotion) {
      startOrRedraw();
    }
  }

  function onMotionPreference(event) {
    reducedMotion = event.matches;
    startOrRedraw();
  }

  const mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  reducedMotion = mediaQuery.matches;
  if (mediaQuery.addEventListener) {
    mediaQuery.addEventListener('change', onMotionPreference);
  } else {
    mediaQuery.addListener(onMotionPreference);
  }
  window.addEventListener('resize', onResize);
  document.addEventListener('visibilitychange', onVisibility);

  measure();
  startOrRedraw();

  return {
    mode: '2d',
    setCoreState(name) {
      if (disposed || !(name in STATE_PARAMS)) {
        return false;
      }
      stateName = name;
      if (reducedMotion) {
        startOrRedraw();
      }
      return true;
    },
    setAudioLevel(level) {
      if (disposed || reducedMotion) {
        audioLevel = 0;
        return false;
      }
      audioLevel = Math.max(0, Math.min(1, Number(level) || 0));
      return true;
    },
    pulse() {
      if (disposed) {
        return false;
      }
      pulseStartedAt = performance.now();
      if (reducedMotion) {
        startOrRedraw();
      }
      return true;
    },
    setAccentFromCSS() {
      accent = readAccent();
      if (reducedMotion) {
        startOrRedraw();
      }
    },
    destroyCore() {
      disposed = true;
      stopLoop();
      window.removeEventListener('resize', onResize);
      document.removeEventListener('visibilitychange', onVisibility);
      if (mediaQuery.removeEventListener) {
        mediaQuery.removeEventListener('change', onMotionPreference);
      } else {
        mediaQuery.removeListener(onMotionPreference);
      }
      ctx.clearRect(0, 0, width, height);
      canvas.width = 0;
      canvas.height = 0;
    }
  };
}
