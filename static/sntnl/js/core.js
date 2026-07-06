import {
  AdditiveBlending,
  BufferGeometry,
  Float32BufferAttribute,
  PerspectiveCamera,
  Points,
  Scene,
  ShaderMaterial,
  Vector3,
  WebGLRenderer
} from '../../lib/three/three.module.js';
import { create2DCore } from './core2d.js';

const STATES = Object.freeze({
  idle: 0,
  listening: 1,
  thinking: 2,
  executing: 3
});

const TRANSITION_MS = 800;
const EXECUTE_FLASH_MS = 600;
const BASE_PARTICLES = 5400;
const MIN_PARTICLES = 3000;
const MAX_DPR = 2;

const VERTEX_SHADER = `
attribute float aSeed;

uniform float uTime;
uniform float uState;
uniform float uStateBlend;
uniform float uPixelRatio;
uniform float uPulse;
uniform float uAudio;

varying float vPulse;
varying float vSeed;

float hash(float n) {
  return fract(sin(n) * 43758.5453123);
}

float noise(vec3 p) {
  return hash(dot(p, vec3(12.9898, 78.233, 37.719)));
}

void main() {
  vec3 pos = position;
  float state = clamp(uState, 0.0, 3.0);

  float wIdle = 1.0 - smoothstep(0.0, 1.0, abs(state - 0.0));
  float wListening = 1.0 - smoothstep(0.0, 1.0, abs(state - 1.0));
  float wThinking = 1.0 - smoothstep(0.0, 1.0, abs(state - 2.0));
  float wExecuting = 1.0 - smoothstep(0.0, 1.0, abs(state - 3.0));
  float wSum = max(0.0001, wIdle + wListening + wThinking + wExecuting);

  wIdle /= wSum;
  wListening /= wSum;
  wThinking /= wSum;
  wExecuting /= wSum;

  float breathe = 1.0 + 0.028 * sin((uTime * 0.7) + (aSeed * 8.0));
  float pulse = 1.0 + 0.055 * sin((uTime * 2.2) + (aSeed * 6.0));
  float listeningPulse = mix(1.0, pulse, wListening);

  float timeScale = mix(0.45, 1.20, wThinking);
  float n = noise(vec3(pos.x + aSeed + uTime * 0.0018 * timeScale, pos.y - uTime * 0.0014 * timeScale, pos.z));
  float turbulence = (n - 0.5) * 0.1 * wThinking;

  float convergence = uPulse * wExecuting;
  float tighten = 1.0 - mix(0.0, 0.34, wListening) - mix(0.0, 0.20, wExecuting);

  vec3 dir = normalize(pos);
  // Live audio (mic while listening, TTS while speaking) breathes the shell
  // outward per-particle so loud moments visibly swell the orb.
  float audioSwell = 1.0 + uAudio * (0.10 + 0.05 * hash(aSeed * 3.1));
  float radial = length(pos) * tighten * breathe * audioSwell * mix(1.0, listeningPulse, wListening);
  vec3 displaced = dir * radial;

  displaced += dir * turbulence;
  displaced.x += 0.16 * sin(uTime * 0.8 * timeScale + aSeed * 9.0) * (0.15 + 0.1 * wIdle + 0.1 * wThinking);
  displaced.y += 0.16 * cos(uTime * 0.8 * timeScale + aSeed * 9.0 + 1.2) * (0.15 + 0.1 * wListening + 0.1 * wThinking);
  displaced.z += 0.16 * sin(uTime * 1.1 * timeScale + aSeed * 11.0) * (0.1 + 0.3 * wThinking);

  vec3 executeTarget = dir * mix(1.0, 0.65, 1.0) * listeningPulse;
  displaced = mix(displaced, executeTarget, convergence);

  vec4 mv = modelViewMatrix * vec4(displaced, 1.0);
  gl_Position = projectionMatrix * mv;

  float depth = clamp(-mv.z, 1.1, 10.0);
  float size = mix(1.8, 9.0, 1.0 / depth);
  float stateSize = mix(1.0, 1.45, wListening + wExecuting * 0.6);
  gl_PointSize = clamp(size * uPixelRatio * stateSize * (1.0 + 0.3 * wThinking) * (1.0 + 0.35 * uAudio), 1.6, 12.0);

  vSeed = aSeed;
  vPulse = convergence;
}
`;

const FRAGMENT_SHADER = `
precision highp float;

uniform vec3 uAccent;
uniform float uState;
uniform float uStateBlend;
uniform float uPulse;
uniform float uAudio;

varying float vSeed;
varying float vPulse;

void main() {
  float dist = distance(gl_PointCoord, vec2(0.5));
  if (dist > 0.5) {
    discard;
  }

  float state = clamp(uState, 0.0, 3.0);
  float wListening = 1.0 - smoothstep(0.0, 1.0, abs(state - 1.0));
  float wThinking = 1.0 - smoothstep(0.0, 1.0, abs(state - 2.0));
  float wExecuting = 1.0 - smoothstep(0.0, 1.0, abs(state - 3.0));

  float base = 1.0 - dist / 0.5;
  float edge = exp(-8.0 * dist * dist);
  float flicker = 0.85 + 0.15 * sin((vSeed * 37.0) + (dist * 26.0));

  float pulseGlow = (1.0 - uStateBlend) * 0.55 + vPulse * 1.5;
  float bright = 0.35 + (0.6 * wThinking) + (1.3 * wExecuting) + pulseGlow + (0.5 * uAudio);
  float breathe = 0.22 + 0.18 * wListening;

  vec3 color = mix(uAccent, vec3(1.0), 0.16 * wThinking + 0.2 * wExecuting + 0.08 * pulseGlow);
  color = mix(color, uAccent * 1.25, wListening);

  float alpha = (base * edge * flicker * bright) + (0.15 * base * wListening);
  gl_FragColor = vec4(color * (0.8 + bright), clamp(alpha, 0.0, 1.0));
}
`;

let activeHandle = null;

function clampTo01(value) {
  return Math.max(0, Math.min(1, value));
}

function parseRgbChannel(channel) {
  const value = Number.parseFloat(channel);
  if (Number.isNaN(value)) {
    return 0;
  }
  return clampTo01(channel.includes('%') ? value / 100 : value / 255);
}

function parseCSSColor(value) {
  if (!value) {
    return [232 / 255, 179 / 255, 74 / 255];
  }

  const hex = value.trim();
  if (hex.startsWith('#')) {
    const body = hex.slice(1);
    if (body.length === 3 || body.length === 4) {
      const r = Number.parseInt(body[0] + body[0], 16);
      const g = Number.parseInt(body[1] + body[1], 16);
      const b = Number.parseInt(body[2] + body[2], 16);
      if (![r, g, b].includes(NaN)) {
        return [r / 255, g / 255, b / 255];
      }
    }

    if (body.length === 6 || body.length === 8) {
      const r = Number.parseInt(body.slice(0, 2), 16);
      const g = Number.parseInt(body.slice(2, 4), 16);
      const b = Number.parseInt(body.slice(4, 6), 16);
      if (![r, g, b].includes(NaN)) {
        return [r / 255, g / 255, b / 255];
      }
    }
  }

  const rgbMatch = /^rgba?\(([^)]*)\)/.exec(hex);
  if (rgbMatch) {
    const parts = rgbMatch[1].split(',').map((entry) => entry.trim());
    if (parts.length >= 3) {
      const r = parseRgbChannel(parts[0]);
      const g = parseRgbChannel(parts[1]);
      const b = parseRgbChannel(parts[2]);
      return [r, g, b];
    }
  }

  return [232 / 255, 179 / 255, 74 / 255];
}

function readAccentFromCSS() {
  const styles = getComputedStyle(document.documentElement);
  const accent = styles.getPropertyValue('--accent').trim();
  return parseCSSColor(accent);
}

function isWeakGPU() {
  const cores = navigator.hardwareConcurrency ?? 4;
  const memory = navigator.deviceMemory ?? 4;
  return cores <= 2 || memory <= 2;
}

function chooseParticleCount(devicePixelRatio) {
  const dprReduction = devicePixelRatio <= 1 ? 0.5 : 1;
  const gpuReduction = isWeakGPU() ? 0.5 : 1;
  const count = Math.round(BASE_PARTICLES * dprReduction * gpuReduction);
  return Math.max(MIN_PARTICLES, count);
}

function buildSphereCloud(count) {
  const geometry = new BufferGeometry();
  const positions = new Float32Array(count * 3);
  const seeds = new Float32Array(count);

  for (let i = 0; i < count; i += 1) {
    const u = Math.random();
    const v = Math.random();
    const theta = 2.0 * Math.PI * u;
    const phi = Math.acos((2.0 * v) - 1.0);
    const radius = 1 + (Math.random() - 0.5) * 0.20;

    const x = Math.sin(phi) * Math.cos(theta) * radius;
    const y = Math.sin(phi) * Math.sin(theta) * radius;
    const z = Math.cos(phi) * radius;

    const index = i * 3;
    positions[index] = x;
    positions[index + 1] = y;
    positions[index + 2] = z;
    seeds[i] = Math.random() * 1000;
  }

  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
  geometry.setAttribute('aSeed', new Float32BufferAttribute(seeds, 1));
  return geometry;
}

function applyCanvasGlow(canvas, color) {
  const [r, g, b] = color;
  const rgb = `${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)}`;
  canvas.style.boxShadow = `0 0 24px 4px rgba(${rgb}, 0.55), 0 0 64px 8px rgba(${rgb}, 0.26)`;
}

function createCoreMaterial(pixelRatio, accent) {
  return new ShaderMaterial({
    uniforms: {
      uTime: { value: 0 },
      uState: { value: STATES.idle },
      uStateBlend: { value: 1 },
      uAccent: { value: new Vector3(...accent) },
      uPixelRatio: { value: pixelRatio },
      uPulse: { value: 0 },
      uAudio: { value: 0 }
    },
    vertexShader: VERTEX_SHADER,
    fragmentShader: FRAGMENT_SHADER,
    blending: AdditiveBlending,
    transparent: true,
    depthWrite: false
  });
}

function clearCanvas(canvas) {
  canvas.width = 1;
  canvas.height = 1;
}

function createCore(canvas) {
  const scene = new Scene();
  const camera = new PerspectiveCamera(45, 1, 0.1, 50);
  camera.position.z = 2.6;

  const rect = canvas.getBoundingClientRect();
  const width = Math.max(2, Math.floor(rect.width || 640));
  const height = Math.max(2, Math.floor(rect.height || 640));

  const devicePixelRatio = Math.min(window.devicePixelRatio || 1, MAX_DPR);
  const renderer = new WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    preserveDrawingBuffer: true
  });
  renderer.setPixelRatio(devicePixelRatio);
  renderer.setSize(width, height, false);

  const particleCount = chooseParticleCount(devicePixelRatio);
  const geometry = buildSphereCloud(particleCount);
  const accent = readAccentFromCSS();
  const material = createCoreMaterial(devicePixelRatio, accent);
  const points = new Points(geometry, material);

  scene.add(points);

  let currentState = STATES.idle;
  let transition = null;
  let currentBlend = 1;
  let pulseStart = 0;
  let pulseActive = false;

  const handle = {
    scene,
    camera,
    renderer,
    points,
    material,
    geometry,
    state: STATES.idle,
    reducedMotion: false,
    rafId: null,
    transition,
    disposed: false,
    transitionMeta: {
      from: STATES.idle,
      to: STATES.idle,
      start: 0
    },
    pulseStart,
    pulseActive
  };

  const setState = (name) => {
    if (handle.disposed) {
      return false;
    }

    const target = STATES[name];
    if (target === undefined) {
      return false;
    }

    if (transition && transition.to === target && name === 'idle') {
      transition = null;
    }

    if (target === currentState) {
      return true;
    }

    transition = {
      from: currentState,
      to: target,
      start: performance.now()
    };
    handle.transitionMeta = transition;
    currentState = target;

    if (target === STATES.executing) {
      triggerPulse();
    }

    renderIfStatic();
    return true;
  };

  const setAccent = () => {
    const [r, g, b] = readAccentFromCSS();
    material.uniforms.uAccent.value.set(r, g, b);
    applyCanvasGlow(canvas, [r, g, b]);
    if (handle.reducedMotion) {
      renderIfStatic();
    }
  };

  const clearTransition = () => {
    if (handle.transitionMeta) {
      currentBlend = 1;
      handle.transitionMeta = {
        from: currentState,
        to: currentState,
        start: 0
      };
      material.uniforms.uStateBlend.value = 1;
    }
  };

  const triggerPulse = () => {
    pulseStart = performance.now();
    pulseActive = true;
    handle.pulseStart = pulseStart;
    handle.pulseActive = true;
  };

  let audioTarget = 0;

  const setLevel = (level) => {
    if (handle.disposed) {
      return false;
    }
    if (handle.reducedMotion) {
      // Stillness was requested: the orb must not move with sound.
      audioTarget = 0;
      material.uniforms.uAudio.value = 0;
      return false;
    }
    audioTarget = clampTo01(Number(level) || 0);
    return true;
  };

  const pulse = () => {
    triggerPulse();
    renderIfStatic();
  };

  const updatePulse = (time) => {
    if (!pulseActive) {
      material.uniforms.uPulse.value = 0;
      return;
    }

    const elapsed = time - pulseStart;
    const ratio = clampTo01(elapsed / EXECUTE_FLASH_MS);
    const remain = 1 - Math.pow(ratio, 1.5);
    if (ratio >= 1) {
      pulseActive = false;
      handle.pulseActive = false;
      material.uniforms.uPulse.value = 0;
    } else {
      material.uniforms.uPulse.value = remain;
    }
  };

  const updateStateUniforms = (time) => {
    if (transition) {
      const delta = (time - transition.start) / TRANSITION_MS;
      const eased = Math.pow(clampTo01(delta), 2.0) * (3.0 - 2.0 * clampTo01(delta));
      material.uniforms.uState.value = transition.from + (transition.to - transition.from) * eased;
      material.uniforms.uStateBlend.value = eased;
      currentBlend = eased;
      if (delta >= 1) {
        material.uniforms.uState.value = transition.to;
        material.uniforms.uStateBlend.value = 1;
        currentBlend = 1;
        transition = null;
        handle.transitionMeta = {
          from: currentState,
          to: currentState,
          start: 0
        };
        handle.transition = null;
      }
      handle.transition = transition;
      return;
    }

    material.uniforms.uState.value = currentState;
    material.uniforms.uStateBlend.value = 1;
    currentBlend = 1;
  };

  const updateCore = (time) => {
    material.uniforms.uTime.value = time * 0.001;
    updateStateUniforms(time);
    updatePulse(time);

    // Fast attack, slow release — speech feels immediate, silence eases off.
    const current = material.uniforms.uAudio.value;
    const rate = audioTarget > current ? 0.5 : 0.12;
    material.uniforms.uAudio.value = current + (audioTarget - current) * rate;

    points.rotation.y = time * 0.00006 * (1.0 + (material.uniforms.uState.value / 2));
    points.rotation.x = Math.sin(time * 0.00003) * 0.2;

    material.uniforms.uPulse.value *= 0.9999;
    renderer.render(scene, camera);
  };

  const onResize = () => {
    const size = canvas.getBoundingClientRect();
    const width = Math.max(2, Math.floor(size.width));
    const height = Math.max(2, Math.floor(size.height));
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
    if (handle.reducedMotion) {
      renderIfStatic();
    }
  };

  const renderIfStatic = () => {
    if (!handle.reducedMotion) {
      return;
    }
    if (handle.disposed) {
      return;
    }
    const now = performance.now();
    updateStateUniforms(now);
    updatePulse(now);
    points.rotation.y = 0.05;
    renderer.render(scene, camera);
    points.rotation.y = 0;
  };

  const tick = (time) => {
    if (handle.disposed || handle.reducedMotion || document.hidden) {
      handle.rafId = null;
      return;
    }

    updateCore(time);
    handle.rafId = requestAnimationFrame(tick);
  };

  const startLoop = () => {
    if (handle.disposed || handle.reducedMotion || document.hidden) {
      return;
    }
    if (handle.rafId) {
      return;
    }
    handle.rafId = requestAnimationFrame(tick);
  };

  const stopLoop = () => {
    if (handle.rafId) {
      cancelAnimationFrame(handle.rafId);
      handle.rafId = null;
    }
  };

  const setReducedMotion = (enabled) => {
    handle.reducedMotion = enabled;
    if (enabled) {
      stopLoop();
      renderIfStatic();
    } else {
      startLoop();
    }
  };

  const destroy = () => {
    if (handle.disposed) {
      return;
    }

    handle.disposed = true;
    stopLoop();
    window.removeEventListener('resize', onResize);
    document.removeEventListener('visibilitychange', onVisibility);

    const mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    if (mediaQuery?.removeEventListener) {
      mediaQuery.removeEventListener('change', onMotionPreference);
    } else if (mediaQuery?.removeListener) {
      mediaQuery.removeListener(onMotionPreference);
    }

    material.dispose();
    geometry.dispose();
    renderer.dispose();
    clearCanvas(canvas);
    canvas.style.boxShadow = '';
    canvas.width = 0;
    canvas.height = 0;
  };

  function onVisibility() {
    if (document.hidden) {
      stopLoop();
      return;
    }
    if (!handle.reducedMotion) {
      startLoop();
    }
  }

  function onMotionPreference(event) {
    setReducedMotion(event.matches);
  }

  const mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  setReducedMotion(mediaQuery.matches);

  if (mediaQuery.addEventListener) {
    mediaQuery.addEventListener('change', onMotionPreference);
  } else {
    mediaQuery.addListener(onMotionPreference);
  }

  window.addEventListener('resize', onResize);
  document.addEventListener('visibilitychange', onVisibility);
  setAccent();
  startLoop();

  return {
    renderer,
    setCoreState: setState,
    pulse,
    setAudioLevel: setLevel,
    setAccentFromCSS: setAccent,
    destroyCore: destroy,
    setReducedMotion,
    getState: () => ({
      state: currentState,
      blend: currentBlend,
      transition
    })
  };
}

function normalizeHandle(api) {
  return {
    mode: api.mode || 'webgl',
    setCoreState: api.setCoreState,
    pulse: api.pulse,
    setAudioLevel: api.setAudioLevel,
    setAccentFromCSS: api.setAccentFromCSS,
    destroyCore: api.destroyCore
  };
}

export function initCore(canvas) {
  if (!canvas || !canvas.getContext) {
    throw new Error('initCore requires a valid canvas element.');
  }

  if (activeHandle && !activeHandle.disposed) {
    activeHandle.destroyCore();
  }

  let created;
  try {
    created = createCore(canvas);
  } catch (error) {
    // WebGL unavailable (headless browser, webgl.disabled profile, no GPU):
    // degrade to the 2D software core rather than CORE · DOWN.
    console.warn('[sntnl] WebGL core unavailable, using 2D fallback', error);
    created = create2DCore(canvas);
  }
  activeHandle = created;
  return normalizeHandle(created);
}

export function setCoreState(name) {
  if (!activeHandle) {
    return false;
  }
  return activeHandle.setCoreState(name);
}

export function pulse() {
  if (!activeHandle) {
    return false;
  }
  return activeHandle.pulse();
}

export function setAudioLevel(level) {
  if (!activeHandle || typeof activeHandle.setAudioLevel !== 'function') {
    return false;
  }
  return activeHandle.setAudioLevel(level);
}

export function setAccentFromCSS() {
  if (!activeHandle) {
    return false;
  }
  activeHandle.setAccentFromCSS();
  return true;
}

export function destroyCore() {
  if (!activeHandle) {
    return false;
  }
  activeHandle.destroyCore();
  activeHandle = null;
  return true;
}
