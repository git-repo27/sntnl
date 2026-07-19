import {
  AdditiveBlending,
  BufferGeometry,
  Float32BufferAttribute,
  LineSegments,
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
// Coming home is an exhale, not a snap (operator: "relax out", then
// "slower by 50%"): releases back to idle take 4.5× the crisp gather-in.
const RELAX_MS = 3600;
const EXECUTE_FLASH_MS = 600;
const BASE_PARTICLES = 5400;
const MIN_PARTICLES = 3000;
const MAX_DPR = 2;
// Reference aesthetic (Jarvis stills): a dense luminous heart inside the
// shell, and a constellation web of fine lines between shell particles.
const CORE_CLUSTER_PARTICLES = 340;
// Interior liquid (operator 2026-07-06: "not seeing the water in the
// sphere") — the reference GIF's fluid fills the volume; these particles
// give the circulation and density waves material to carry inside the glass.
const INTERIOR_PARTICLES = 4800;
// +10% density in a band where the old dotted ring used to sit (~0.72r) —
// a subtle denser current in the liquid marking the same orbit.
const LIQUID_BAND_PARTICLES = 480;
// A smidge more fill between the ring and the heart (operator 2026-07-07):
// the mid-interior (0.36–0.70r) reads fuller in the animation's early frame.
const MID_FILL_PARTICLES = 520;
// Operator taste pass 2026-07-06: the web IS the aesthetic — denser lines,
// smaller/crisper points that read as constellation nodes, not spheres.
// Jarvis2 reference: a crystalline lattice — MANY SHORT links between close
// points (little triangles), not long chords. Dense hubs, tight link radius.
const WEB_HUB_STRIDE = 3;
const WEB_LINKS_PER_HUB = 2;
const WEB_MAX_DIST = 0.42;
// Neural-pathway pass (operator 2026-07-06): dendrite polylines from the
// core cluster through the interior to shell hubs.
const DENDRITE_COUNT = 64;

// Shared GLSL: uniforms + the displacement field. The particle shader, the
// constellation-line shader, and nothing else may define this math — lines
// must land exactly on the particles they connect, so there is one source.
const SHARED_UNIFORMS_GLSL = `
uniform float uTime;
uniform float uState;
uniform float uStateBlend;
uniform float uPulse;
uniform float uAudio;
uniform float uAudioLow;
uniform float uAudioMid;
uniform float uAudioHigh;
uniform float uRelease;
uniform float uStageScale;
`;

const DISPLACE_GLSL = `
float hash(float n) {
  return fract(sin(n) * 43758.5453123);
}

float noise(vec3 p) {
  return hash(dot(p, vec3(12.9898, 78.233, 37.719)));
}

vec4 stateWeights() {
  float state = clamp(uState, 0.0, 3.0);
  float wIdle = 1.0 - smoothstep(0.0, 1.0, abs(state - 0.0));
  float wListening = 1.0 - smoothstep(0.0, 1.0, abs(state - 1.0));
  float wThinking = 1.0 - smoothstep(0.0, 1.0, abs(state - 2.0));
  float wExecuting = 1.0 - smoothstep(0.0, 1.0, abs(state - 3.0));
  float wSum = max(0.0001, wIdle + wListening + wThinking + wExecuting);
  return vec4(wIdle, wListening, wThinking, wExecuting) / wSum;
}

// Coherent liquid drift (reference: the operator's fluid-sphere animation).
// Depends only on position+time — NOT the per-particle seed — so neighboring
// particles (and the line endpoints riding the same math) flow together like
// fluid instead of jittering independently.
vec3 liquidFlow(vec3 pos, float timeScale) {
  float t = uTime * timeScale;
  vec3 flow = vec3(
    sin(t * 0.21 + pos.y * 2.3 + pos.z * 1.7),
    sin(t * 0.17 + pos.x * 2.1 + pos.z * 2.6 + 2.1),
    sin(t * 0.19 + pos.x * 1.9 + pos.y * 2.2 + 4.2)
  );
  flow += 0.5 * vec3(
    sin(t * 0.33 + pos.y * 4.7),
    sin(t * 0.29 + pos.z * 4.3 + 1.3),
    sin(t * 0.31 + pos.x * 4.9 + 2.7)
  );
  return flow;
}

// The slosh surge: one directional wave that slowly wanders and periodically
// builds and crashes against the inside of the sphere — water in a ball.
vec3 sloshDirection() {
  return normalize(vec3(cos(uTime * 0.11), 0.35 * sin(uTime * 0.07), sin(uTime * 0.11)));
}

float sloshSurge(vec3 pos) {
  float crash = 0.55 + 0.45 * sin(uTime * 0.13);
  return sin(uTime * 0.5 - dot(pos, sloshDirection()) * 3.0) * crash;
}

// Traveling luminosity clouds — the video's pooled-liquid density, faked as
// brightness waves migrating through the volume; the slosh crest brightens
// the interior where the wave is crashing.
float densityWave(vec3 pos) {
  float a = sin(uTime * 0.23 + dot(pos, vec3(2.2, 1.7, 2.9)));
  float b = sin(uTime * 0.31 + dot(pos, vec3(3.8, 2.9, 1.6)) + 1.9);
  float interiorness = 1.0 - smoothstep(0.80, 0.92, length(pos));
  return clamp(0.5 + 0.25 * a + 0.25 * b + 0.30 * sloshSurge(pos) * interiorness, 0.0, 1.3);
}

vec3 displace(vec3 pos, float seed, vec4 w, float liquid) {
  // Jiggle halved (operator 2026-07-06): the per-particle wobble was what
  // read as the busy "exit effect" — half-speed breathe and pulse.
  float breathe = 1.0 + 0.028 * sin((uTime * 0.35) + (seed * 8.0));
  float pulse = 1.0 + 0.055 * sin((uTime * 1.1) + (seed * 6.0));
  float listeningPulse = mix(1.0, pulse, w.y);

  float timeScale = mix(0.45, 1.20, w.z);

  float convergence = uPulse * w.w;
  float tighten = 1.0 - mix(0.0, 0.34, w.y) - mix(0.0, 0.20, w.w);

  vec3 dir = normalize(pos);
  // Voice lives in the shell: lows swell the whole sphere, mids ripple it
  // per-particle so speech visibly runs across the surface.
  float audioSwell = 1.0 + (uAudioLow * 0.16 + uAudio * 0.05) * (0.7 + 0.6 * hash(seed * 3.1));
  float ripple = uAudioMid * 0.10 * sin(uTime * 6.0 + seed * 23.0);
  float radial = length(pos) * tighten * breathe * audioSwell * mix(1.0, listeningPulse, w.y);
  vec3 displaced = dir * (radial + ripple);

  // Two-material design (operator vision 2026-07-06): liquid particles are
  // the GIF's water — they slosh and shear hard, now filling the ball to
  // the glass; crystal particles (the Jarvis2 lattice) carry NO liquid
  // motion at all. Membership is an explicit per-vertex flag ("liquid"),
  // not a radius guess, so wobble can never leak back into the lattice.
  // Both materials share the object rotation, so they turn together.
  float stir = 0.10 * (0.85 + 0.5 * w.z + 0.6 * uAudio + 0.4 * uAudioMid);
  displaced += liquidFlow(pos, timeScale) * stir * (1.6 * liquid);
  // The wave: liquid surges along a wandering direction and crashes against
  // the shell — bounded (pure sinusoids), so nothing winds.
  displaced += sloshDirection() * sloshSurge(pos) * 0.12 * liquid;

  // Contained capsule (operator 2026-07-06): the water may not pass the
  // glass. Escaped liquid used to mingle with the lattice and read as the
  // constellation moving; now crests compress against the boundary, which
  // is also what real water in a ball does.
  float rNow = length(displaced);
  displaced *= mix(1.0, min(rNow, 0.95) / max(rNow, 0.0001), liquid);

  // Differential shear, BOUNDED: an earlier accumulating version wound the
  // lattice links around the sphere until the web smeared into streaks.
  // Oscillating shear gives the same inner-slides-past-outer liquid reading
  // but always returns home; net rotation stays rigid (points.rotation.y).
  float shear = (0.55 + 0.9 * uAudio)
    * sin(uTime * 0.22 + length(pos) * 2.0)
    * (1.0 - abs(dir.y))
    * liquid;
  float cs = cos(shear);
  float sn = sin(shear);
  displaced = vec3(
    displaced.x * cs - displaced.z * sn,
    displaced.y,
    displaced.x * sn + displaced.z * cs
  );

  vec3 executeTarget = dir * 0.65 * listeningPulse;
  return mix(displaced, executeTarget, convergence);
}
`;

const VERTEX_SHADER = `
attribute float aSeed;
attribute float aCore;
attribute float aLiquid;

uniform float uPixelRatio;
${SHARED_UNIFORMS_GLSL}
varying float vPulse;
varying float vSeed;
varying float vCore;
varying float vWave;
varying float vFlare;
${DISPLACE_GLSL}
void main() {
  vec4 w = stateWeights();
  vec3 displaced = displace(position, aSeed, w, max(aLiquid, aCore));
  vWave = densityWave(position);

  // Synapses: connection points light up briefly on their own random
  // schedules. The heart beats with an irregular, living rhythm — two
  // incommensurate slow waves plus a rare deeper surge.
  float flare = pow(max(0.0, sin(uTime * 0.9 + aSeed * 37.0)), 24.0) * (1.0 - aCore);
  float heartbeat = aCore * (
    0.10 * sin(uTime * 0.9)
    + 0.08 * sin(uTime * 1.37 + 1.7)
    + 0.25 * pow(max(0.0, sin(uTime * 0.23 + 0.5)), 10.0)
  );
  vFlare = 0.9 * flare + 1.2 * max(heartbeat, 0.0);
  // The core cluster stays gathered at the heart — audio makes it blaze
  // and swell in place rather than scatter with the shell.
  displaced = mix(displaced, position * (1.0 + 0.35 * uAudioLow + 0.12 * uAudio), aCore);

  vec4 mv = modelViewMatrix * vec4(displaced, 1.0);
  gl_Position = projectionMatrix * mv;

  float depth = clamp(-mv.z, 1.1, 10.0);
  float size = mix(1.4, 6.5, 1.0 / depth);
  float stateSize = mix(1.0, 1.45, w.y + w.w * 0.6);
  float sparkle = (1.0 + 0.24 * uAudio + 0.22 * uAudioHigh * (0.4 + 1.2 * hash(aSeed * 7.7)))
    * (1.0 + 0.55 * flare + 0.6 * max(heartbeat, 0.0));
  float coreSize = 1.0 + aCore * (1.15 + 1.8 * uAudioLow + 0.6 * uAudioMid);
  float sizeCap = mix(10.0, 22.0, aCore) * uStageScale;
  // uStageScale: additive glow dilutes on big windows and over-packs on
  // small ones — points scale with the canvas so density stays constant.
  gl_PointSize = clamp(size * uPixelRatio * stateSize * (1.0 + 0.3 * w.z) * sparkle * coreSize * uStageScale, 1.4, sizeCap);

  vSeed = aSeed;
  vPulse = uPulse * w.w;
  vCore = aCore;
}
`;

const FRAGMENT_SHADER = `
precision highp float;

uniform vec3 uAccent;
${SHARED_UNIFORMS_GLSL}
varying float vSeed;
varying float vPulse;
varying float vCore;
varying float vWave;
varying float vFlare;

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
  float edge = exp(-12.0 * dist * dist);
  float flicker = 0.85 + 0.15 * sin((vSeed * 37.0) + (dist * 26.0));

  float pulseGlow = (1.0 - uStateBlend) * 0.55 + vPulse * 1.5;
  float bright = 0.357 + (0.6 * wThinking) + (1.3 * wExecuting) + pulseGlow + (0.45 * uAudio) + (0.35 * uAudioLow);
  // The heart blazes with the voice's low end; synapse flares and the
  // heartbeat ride on top of everything.
  bright += vCore * (0.3 + 1.1 * uAudioLow) + vFlare;
  float breathe = 0.22 + 0.18 * wListening;

  vec3 color = mix(uAccent, vec3(1.0), 0.16 * wThinking + 0.2 * wExecuting + 0.08 * pulseGlow);
  color = mix(color, uAccent * 1.25, wListening);
  color = mix(color, vec3(1.0), vCore * (0.22 + 0.30 * uAudioLow));

  float alpha = (base * edge * flicker * bright) + (0.15 * base * wListening);
  // Core points overlap heavily under additive blending — keep each faint.
  alpha *= mix(1.0, 0.40, vCore);
  // Liquid density: luminosity clouds migrate through the volume (the heart
  // stays steady — waves are a volume effect, not a soma effect). High
  // contrast so pooling reads as water.
  alpha *= mix(0.40 + 1.00 * vWave, 1.0, vCore);
  // Whole-avatar brightness +10% (operator pass).
  gl_FragColor = vec4(color * (0.8 + bright) * 1.10, clamp(alpha, 0.0, 1.0));
}
`;

const LINE_VERTEX_SHADER = `
attribute float aSeed;
attribute float aT;
attribute float aLineSeed;
attribute float aDendrite;

${SHARED_UNIFORMS_GLSL}
varying float vSeed;
varying float vWave;
varying float vT;
varying float vLineSeed;
varying float vDendrite;
${DISPLACE_GLSL}
void main() {
  vec4 w = stateWeights();
  // Lines are crystal at the shell and liquid near the heart: dendrites sway
  // with the water at their inner reaches, the web (all shell) stays still.
  float liquid = 1.0 - smoothstep(0.60, 0.85, length(position));
  vec3 displaced = displace(position, aSeed, w, liquid);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(displaced, 1.0);
  vSeed = aSeed;
  vWave = densityWave(position);
  vT = aT;
  vLineSeed = aLineSeed;
  vDendrite = aDendrite;
}
`;

const LINE_FRAGMENT_SHADER = `
precision highp float;

uniform vec3 uAccent;
${SHARED_UNIFORMS_GLSL}
varying float vSeed;
varying float vWave;
varying float vT;
varying float vLineSeed;
varying float vDendrite;

float lhash(float n) {
  return fract(sin(n) * 43758.5453123);
}

void main() {
  float state = clamp(uState, 0.0, 3.0);
  float wListening = 1.0 - smoothstep(0.0, 1.0, abs(state - 1.0));
  float shimmer = 0.60 + 0.40 * sin(uTime * 1.7 + vSeed * 13.0);
  // The neural web: clearly present at rest (Jarvis2), luminous when spoken
  // to, pulsing with the liquid density waves.
  float alpha = (0.315 + 0.06 * wListening) * shimmer * (1.0 + 1.6 * uAudioHigh + 0.7 * uAudio);
  alpha *= (0.65 + 0.55 * vWave);
  // Dendrites read a step brighter (+10%, operator pass).
  alpha *= mix(1.0, 1.10, vDendrite);
  vec3 color = mix(uAccent, vec3(1.0), 0.12 + 0.25 * uAudioHigh);

  // Neurons firing: each line runs its own sparse schedule; a bright signal
  // travels aT 0→1 when its cycle fires. Dendrites fire more often — they
  // carry signals between the heart and the shell. And occasionally the
  // whole web cascades for one beat: a thought passing through.
  float cycle = uTime * 0.30 + vLineSeed * 0.73;
  float ci = floor(cycle);
  float cascade = step(0.955, lhash(floor(uTime / 7.0) * 5.13 + 0.31));
  // Cascade discharge (release variant A): letting go dispatches the
  // captured thought — for ~2s after the exhale begins the gates swing
  // open and the whole web fires, then settles back to sparse idle.
  float discharge = exp(-max(uTime - uRelease, 0.0) * 1.6);
  cascade = max(cascade, discharge);
  float gateThreshold = mix(mix(0.93, 0.70, vDendrite), 0.30, clamp(cascade, 0.0, 1.0));
  float gate = step(gateThreshold, lhash(ci * 3.7 + vLineSeed * 13.1));
  float travel = fract(cycle) * 1.3 - 0.15;
  float span = vT - travel;
  float pulse = gate * exp(-160.0 * span * span) * (0.9 + 0.6 * uAudio + 0.5 * discharge);
  alpha += pulse * 0.5;
  color = mix(color, vec3(1.0), clamp(pulse, 0.0, 0.9));

  // Whole-avatar brightness +10% (operator pass).
  gl_FragColor = vec4(color * 1.10, clamp(alpha, 0.0, 0.85));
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

function buildSphereCloud(shellCount, interiorCount, coreCount) {
  const total = shellCount + interiorCount + coreCount;
  const geometry = new BufferGeometry();
  const positions = new Float32Array(total * 3);
  const seeds = new Float32Array(total);
  const cores = new Float32Array(total);
  const liquids = new Float32Array(total);

  for (let i = 0; i < total; i += 1) {
    const isInterior = i >= shellCount && i < shellCount + interiorCount;
    const isCore = i >= shellCount + interiorCount;
    const u = Math.random();
    const v = Math.random();
    const theta = 2.0 * Math.PI * u;
    const phi = Math.acos((2.0 * v) - 1.0);
    // Shell particles sit on the sphere; interior particles fill the volume
    // (the liquid); core-cluster particles crowd the center (the heart).
    // Interior liquid fills the ball to the glass (0.25→0.97), biased toward
    // the outer edges so the sphere reads full, not hollow-rimmed. The first
    // slice of interior particles forms the dotted-ring band at ~0.72r; the
    // second fills the mid-interior between the ring and the heart.
    const interiorIndex = i - shellCount;
    const isBand = isInterior && interiorIndex < LIQUID_BAND_PARTICLES;
    const isMidFill = isInterior && !isBand
      && interiorIndex < LIQUID_BAND_PARTICLES + MID_FILL_PARTICLES;
    const radius = isCore
      ? 0.04 + Math.pow(Math.random(), 1.6) * 0.30
      : isBand
        ? 0.70 + Math.random() * 0.08
        : isMidFill
          ? 0.36 + Math.random() * 0.34
          : isInterior
            ? 0.25 + Math.pow(Math.random(), 0.75) * 0.72
            : 1 + (Math.random() - 0.5) * 0.20;

    const x = Math.sin(phi) * Math.cos(theta) * radius;
    const y = Math.sin(phi) * Math.sin(theta) * radius;
    const z = Math.cos(phi) * radius;

    const index = i * 3;
    positions[index] = x;
    positions[index + 1] = y;
    positions[index + 2] = z;
    seeds[i] = Math.random() * 1000;
    cores[i] = isCore ? 1 : 0;
    liquids[i] = isInterior || isCore ? 1 : 0;
  }

  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
  geometry.setAttribute('aSeed', new Float32BufferAttribute(seeds, 1));
  geometry.setAttribute('aCore', new Float32BufferAttribute(cores, 1));
  geometry.setAttribute('aLiquid', new Float32BufferAttribute(liquids, 1));
  return geometry;
}

// Neural web: connect a strided subset of shell particles ("hubs") to their
// nearest hub neighbors, PLUS dendrites — polyline pathways radiating from
// the core cluster (soma) through the sphere interior out to shell hubs, so
// the volume reads as neural tissue instead of an empty shell. Line endpoints
// copy the exact position+seed of the particles they join, and the line
// shader reuses the same displacement math — so the web tracks the moving
// cloud precisely.
function buildLineWeb(cloudGeometry, shellCount, coreCount) {
  const cloudPositions = cloudGeometry.getAttribute('position').array;
  const cloudSeeds = cloudGeometry.getAttribute('aSeed').array;
  const totalCount = cloudSeeds.length;
  const coreStart = totalCount - coreCount;

  const hubs = [];
  for (let i = 0; i < shellCount; i += WEB_HUB_STRIDE) {
    hubs.push(i);
  }

  const pairs = new Set();
  for (let a = 0; a < hubs.length; a += 1) {
    const ia = hubs[a] * 3;
    const nearest = [];
    for (let b = 0; b < hubs.length; b += 1) {
      if (a === b) continue;
      const ib = hubs[b] * 3;
      const dx = cloudPositions[ia] - cloudPositions[ib];
      const dy = cloudPositions[ia + 1] - cloudPositions[ib + 1];
      const dz = cloudPositions[ia + 2] - cloudPositions[ib + 2];
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > WEB_MAX_DIST * WEB_MAX_DIST) continue;
      nearest.push([d2, b]);
    }
    nearest.sort((p, q) => p[0] - q[0]);
    for (let k = 0; k < Math.min(WEB_LINKS_PER_HUB, nearest.length); k += 1) {
      const b = nearest[k][1];
      pairs.add(a < b ? `${a}:${b}` : `${b}:${a}`);
    }
  }

  // Dendrites: soma particle → two interior waypoints → shell hub.
  // Waypoints are radial interpolations with tangential wander, giving each
  // pathway an organic curve through the volume.
  // Signal plumbing (neurons firing): every line vertex carries its position
  // along the path (aT 0→1), a per-line identity (aLineSeed, constant across
  // the line so pulses stay coherent), and a dendrite flag. Dendrite aT is
  // cumulative across the polyline so a signal travels soma→shell unbroken.
  const dendriteVerts = [];
  const dendriteSeeds = [];
  const dendriteTs = [];
  const dendriteLineSeeds = [];
  const dendriteCount = Math.min(DENDRITE_COUNT, coreCount);
  for (let d = 0; d < dendriteCount; d += 1) {
    const somaIndex = coreStart + Math.floor(Math.random() * coreCount);
    const hubIndex = hubs[Math.floor(Math.random() * hubs.length)];
    const sx = cloudPositions[somaIndex * 3];
    const sy = cloudPositions[somaIndex * 3 + 1];
    const sz = cloudPositions[somaIndex * 3 + 2];
    const hx = cloudPositions[hubIndex * 3];
    const hy = cloudPositions[hubIndex * 3 + 1];
    const hz = cloudPositions[hubIndex * 3 + 2];
    const somaSeed = cloudSeeds[somaIndex];
    const hubSeed = cloudSeeds[hubIndex];
    const pathSeed = Math.random() * 1000;

    let prev = [sx, sy, sz, somaSeed];
    let prevT = 0;
    for (const t of [0.42, 0.74, 1.0]) {
      const wander = t < 1.0 ? 0.16 : 0;
      const point = t < 1.0
        ? [
            sx + (hx - sx) * t + (Math.random() - 0.5) * wander,
            sy + (hy - sy) * t + (Math.random() - 0.5) * wander,
            sz + (hz - sz) * t + (Math.random() - 0.5) * wander,
            somaSeed + (hubSeed - somaSeed) * t
          ]
        : [hx, hy, hz, hubSeed];
      dendriteVerts.push(prev[0], prev[1], prev[2], point[0], point[1], point[2]);
      dendriteSeeds.push(prev[3], point[3]);
      dendriteTs.push(prevT, t);
      dendriteLineSeeds.push(pathSeed, pathSeed);
      prev = point;
      prevT = t;
    }
  }

  const webVertCount = pairs.size * 2;
  const dendriteVertCount = dendriteSeeds.length;
  const totalVerts = webVertCount + dendriteVertCount;
  const positions = new Float32Array(totalVerts * 3);
  const seeds = new Float32Array(totalVerts);
  const ts = new Float32Array(totalVerts);
  const lineSeeds = new Float32Array(totalVerts);
  const dendriteFlags = new Float32Array(totalVerts);
  let cursor = 0;
  for (const key of pairs) {
    const [a, b] = key.split(':').map(Number);
    const segSeed = Math.random() * 1000;
    let end = 0;
    for (const hubIndex of [hubs[a], hubs[b]]) {
      const src = hubIndex * 3;
      const dst = cursor * 3;
      positions[dst] = cloudPositions[src];
      positions[dst + 1] = cloudPositions[src + 1];
      positions[dst + 2] = cloudPositions[src + 2];
      seeds[cursor] = cloudSeeds[hubIndex];
      ts[cursor] = end;
      lineSeeds[cursor] = segSeed;
      cursor += 1;
      end = 1;
    }
  }
  positions.set(dendriteVerts, cursor * 3);
  seeds.set(dendriteSeeds, cursor);
  ts.set(dendriteTs, cursor);
  lineSeeds.set(dendriteLineSeeds, cursor);
  dendriteFlags.fill(1, cursor);

  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
  geometry.setAttribute('aSeed', new Float32BufferAttribute(seeds, 1));
  geometry.setAttribute('aT', new Float32BufferAttribute(ts, 1));
  geometry.setAttribute('aLineSeed', new Float32BufferAttribute(lineSeeds, 1));
  geometry.setAttribute('aDendrite', new Float32BufferAttribute(dendriteFlags, 1));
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
      uAudio: { value: 0 },
      uAudioLow: { value: 0 },
      uAudioMid: { value: 0 },
      uAudioHigh: { value: 0 },
      uRelease: { value: -1000 },
      uStageScale: { value: 1 }
    },
    vertexShader: VERTEX_SHADER,
    fragmentShader: FRAGMENT_SHADER,
    blending: AdditiveBlending,
    transparent: true,
    depthWrite: false
  });
}

function createLineMaterial(coreMaterial) {
  // Shares the particle material's uniform objects, so one update per frame
  // drives both the cloud and the web identically.
  return new ShaderMaterial({
    uniforms: coreMaterial.uniforms,
    vertexShader: LINE_VERTEX_SHADER,
    fragmentShader: LINE_FRAGMENT_SHADER,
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
  // 2.6 → 2.89: avatar ~10% smaller so the outer web clears the edge fades.
  camera.position.z = 2.89;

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
  const geometry = buildSphereCloud(
    particleCount,
    INTERIOR_PARTICLES + LIQUID_BAND_PARTICLES + MID_FILL_PARTICLES,
    CORE_CLUSTER_PARTICLES
  );
  const accent = readAccentFromCSS();
  const material = createCoreMaterial(devicePixelRatio, accent);
  const points = new Points(geometry, material);

  const lineGeometry = buildLineWeb(geometry, particleCount, CORE_CLUSTER_PARTICLES);
  const lineMaterial = createLineMaterial(material);
  const lines = new LineSegments(lineGeometry, lineMaterial);
  // Child of the points object: the web inherits the cloud's rotation.
  points.add(lines);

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
      start: performance.now(),
      duration: target === STATES.idle ? RELAX_MS : TRANSITION_MS
    };
    handle.transitionMeta = transition;
    currentState = target;

    if (target === STATES.executing) {
      triggerPulse();
    }

    if (target === STATES.idle) {
      // Release moment: the shaders' discharge clock starts now.
      material.uniforms.uRelease.value = performance.now() * 0.001;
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

  const audioTargets = { level: 0, low: 0, mid: 0, high: 0 };

  const zeroAudioUniforms = () => {
    audioTargets.level = 0;
    audioTargets.low = 0;
    audioTargets.mid = 0;
    audioTargets.high = 0;
    material.uniforms.uAudio.value = 0;
    material.uniforms.uAudioLow.value = 0;
    material.uniforms.uAudioMid.value = 0;
    material.uniforms.uAudioHigh.value = 0;
  };

  const setLevel = (level) => {
    if (handle.disposed) {
      return false;
    }
    if (handle.reducedMotion) {
      // Stillness was requested: the orb must not move with sound.
      zeroAudioUniforms();
      return false;
    }
    audioTargets.level = clampTo01(Number(level) || 0);
    return true;
  };

  const setBands = (low, mid, high) => {
    if (handle.disposed) {
      return false;
    }
    if (handle.reducedMotion) {
      zeroAudioUniforms();
      return false;
    }
    audioTargets.low = clampTo01(Number(low) || 0);
    audioTargets.mid = clampTo01(Number(mid) || 0);
    audioTargets.high = clampTo01(Number(high) || 0);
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
      const delta = (time - transition.start) / (transition.duration || TRANSITION_MS);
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

  let rotAngle = 0;
  let lastTickTime = null;

  const updateCore = (time) => {
    material.uniforms.uTime.value = time * 0.001;
    updateStateUniforms(time);
    updatePulse(time);

    // Fast attack, slow release — speech feels immediate, silence eases off.
    const smooth = (uniform, target, attack, release) => {
      const current = uniform.value;
      const rate = target > current ? attack : release;
      uniform.value = current + (target - current) * rate;
    };
    smooth(material.uniforms.uAudio, audioTargets.level, 0.5, 0.12);
    smooth(material.uniforms.uAudioLow, audioTargets.low, 0.45, 0.10);
    smooth(material.uniforms.uAudioMid, audioTargets.mid, 0.55, 0.14);
    smooth(material.uniforms.uAudioHigh, audioTargets.high, 0.65, 0.18);

    // Incremental rotation: the angle only ever advances by speed×dt, so a
    // state change glides the speed instead of unwinding the absolute angle
    // (the old time×speed formula corkscrewed on every transition). The dt
    // cap is generous (1s) so background-tab throttling keeps TRUE rotation
    // pace — a tight cap made it run slow while unfocused, then visibly
    // "speed up" on resume.
    const dt = lastTickTime === null ? 16 : Math.min(time - lastTickTime, 1000);
    lastTickTime = time;
    rotAngle += dt * 0.00006 * (1.0 + (material.uniforms.uState.value / 2));
    points.rotation.y = rotAngle;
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
    // Constant glow density at any window size (reference stage ≈ 840px
    // tall): bigger canvas → bigger points, so the additive light doesn't
    // dilute on maximized windows or over-pack on small ones.
    material.uniforms.uStageScale.value = Math.min(1.7, Math.max(0.75, height / 840));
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
      zeroAudioUniforms();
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
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }

    const mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    if (mediaQuery?.removeEventListener) {
      mediaQuery.removeEventListener('change', onMotionPreference);
    } else if (mediaQuery?.removeListener) {
      mediaQuery.removeListener(onMotionPreference);
    }

    material.dispose();
    geometry.dispose();
    lineMaterial.dispose();
    lineGeometry.dispose();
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
  // The window resize event misses layout-only changes — notably the CSS
  // auto-fit zoom applying just after load, which left the camera aspect
  // computed against the pre-zoom rect (verticals looked compressed until
  // the user zoomed). ResizeObserver fires on the settled layout.
  let resizeObserver = null;
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => onResize());
    resizeObserver.observe(canvas);
  }
  setAccent();
  startLoop();

  return {
    renderer,
    setCoreState: setState,
    pulse,
    setAudioLevel: setLevel,
    setAudioBands: setBands,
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
    setAudioBands: api.setAudioBands,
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

export function setAudioBands(low, mid, high) {
  if (!activeHandle) {
    return false;
  }
  if (typeof activeHandle.setAudioBands === 'function') {
    return activeHandle.setAudioBands(low, mid, high);
  }
  // 2D fallback core has no band uniforms — fold bands into its amplitude.
  if (typeof activeHandle.setAudioLevel === 'function') {
    return activeHandle.setAudioLevel(Math.max(low || 0, mid || 0, high || 0));
  }
  return false;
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

// Window seam, same convention as sntnlTheme / sntnlTerminalDock: lets the
// visual harness (and future panels) drive the orb without module plumbing.
if (typeof window !== 'undefined') {
  window.sntnlCore = { setCoreState, pulse, setAudioLevel, setAudioBands, setAccentFromCSS };
}
