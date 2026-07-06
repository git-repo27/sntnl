// Audio-reactive orb (voice addenda V3): one native Web-Audio AnalyserNode
// measures whatever is audibly happening — the mic while recording, the TTS
// ack while Jarvis speaks — and feeds a normalized RMS level into the core
// via setAudioLevel(). No dependency, no network; reduced motion disables
// the whole loop so the orb stays still for users who asked for stillness.
import { setAudioLevel } from './core.js';

let context = null;
let micSource = null;
let micAnalyser = null;
let elementWatchers = 0;
let rafId = null;
let sampleBuffer = null;

function reducedMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function getContext() {
  if (!context) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    context = new Ctx();
  }
  // Contexts created outside a user gesture start suspended; both call
  // sites (SPACE press, ack playback) are gesture-adjacent, so resume is
  // safe fire-and-forget.
  if (context.state === 'suspended') {
    context.resume().catch(() => {});
  }
  return context;
}

function levelFrom(analyser) {
  if (!analyser) return 0;
  if (!sampleBuffer || sampleBuffer.length !== analyser.fftSize) {
    sampleBuffer = new Uint8Array(analyser.fftSize);
  }
  analyser.getByteTimeDomainData(sampleBuffer);
  let sum = 0;
  for (let i = 0; i < sampleBuffer.length; i += 1) {
    const centered = (sampleBuffer[i] - 128) / 128;
    sum += centered * centered;
  }
  const rms = Math.sqrt(sum / sampleBuffer.length);
  // Speech RMS rarely exceeds ~0.35; scale so normal speech reads ~0.5-1.
  return Math.min(1, rms * 3);
}

const activeElementAnalysers = new Set();

function loop() {
  let level = levelFrom(micAnalyser);
  for (const analyser of activeElementAnalysers) {
    level = Math.max(level, levelFrom(analyser));
  }
  setAudioLevel(level);
  if (micAnalyser || activeElementAnalysers.size > 0) {
    rafId = requestAnimationFrame(loop);
  } else {
    rafId = null;
    setAudioLevel(0);
  }
}

function ensureLoop() {
  if (rafId === null && (micAnalyser || activeElementAnalysers.size > 0)) {
    rafId = requestAnimationFrame(loop);
  }
}

export function watchMicStream(stream) {
  if (!stream || reducedMotion()) return false;
  const ctx = getContext();
  if (!ctx) return false;
  stopMicWatch();
  try {
    micSource = ctx.createMediaStreamSource(stream);
    micAnalyser = ctx.createAnalyser();
    micAnalyser.fftSize = 512;
    micSource.connect(micAnalyser);
  } catch (_) {
    micSource = null;
    micAnalyser = null;
    return false;
  }
  ensureLoop();
  return true;
}

export function stopMicWatch() {
  if (micSource) {
    try { micSource.disconnect(); } catch (_) {}
  }
  micSource = null;
  micAnalyser = null;
  if (activeElementAnalysers.size === 0) {
    setAudioLevel(0);
  }
}

export function watchAckAudio(audio) {
  if (!audio || reducedMotion()) return false;
  const ctx = getContext();
  if (!ctx) return false;
  let source;
  let analyser;
  try {
    source = ctx.createMediaElementSource(audio);
    analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser);
    // A MediaElementSource silences the element unless rerouted to output.
    analyser.connect(context.destination);
  } catch (_) {
    return false;
  }
  activeElementAnalysers.add(analyser);
  elementWatchers += 1;
  const release = () => {
    activeElementAnalysers.delete(analyser);
    elementWatchers = Math.max(0, elementWatchers - 1);
    try { source.disconnect(); } catch (_) {}
    try { analyser.disconnect(); } catch (_) {}
    if (!micAnalyser && activeElementAnalysers.size === 0) {
      setAudioLevel(0);
    }
  };
  audio.addEventListener('ended', release, { once: true });
  audio.addEventListener('error', release, { once: true });
  ensureLoop();
  return true;
}
