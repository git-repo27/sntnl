// Audio-reactive orb (voice addenda V3, upgraded): one native Web-Audio
// AnalyserNode measures whatever is audibly happening — the mic while
// recording, the TTS ack while Jarvis speaks — and feeds the core both a
// normalized RMS level (setAudioLevel) and three frequency bands
// (setAudioBands: lows swell the sphere, mids ripple the shell, highs make
// the constellation web sparkle). No dependency, no network; reduced motion
// disables the whole loop so the orb stays still for users who asked for
// stillness.
import { setAudioLevel, setAudioBands } from './core.js';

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

let freqBuffer = null;

function bandAverage(from, to) {
  let sum = 0;
  const hi = Math.min(to, freqBuffer.length - 1);
  for (let i = from; i <= hi; i += 1) {
    sum += freqBuffer[i];
  }
  return sum / Math.max(1, hi - from + 1) / 255;
}

function bandsFrom(analyser) {
  if (!analyser) return [0, 0, 0];
  if (!freqBuffer || freqBuffer.length !== analyser.frequencyBinCount) {
    freqBuffer = new Uint8Array(analyser.frequencyBinCount);
  }
  analyser.getByteFrequencyData(freqBuffer);
  // fftSize 512 → bin width = sampleRate/512 (~94 Hz at 48 kHz).
  // Speech: lows ~90-400 Hz (voicing), mids ~400-2.2 kHz (vowels),
  // highs ~2.2-9 kHz (consonants/sibilance). Gains normalize speech to ~0-1.
  const low = Math.min(1, bandAverage(1, 4) * 2.4);
  const mid = Math.min(1, bandAverage(5, 23) * 2.8);
  const high = Math.min(1, bandAverage(24, 96) * 3.4);
  return [low, mid, high];
}

const activeElementAnalysers = new Set();

let waveformEl = null;

function setWaveformLevel(level) {
  // Decibel dynamics on the Audio I/O bar (operator 2026-07-07): the dashed
  // line thickens with the live level via a CSS variable.
  if (waveformEl === null) {
    waveformEl = document.getElementById('audio-waveform') || false;
  }
  if (waveformEl) {
    waveformEl.style.setProperty('--vu', level.toFixed(3));
  }
}

// Current mic RMS for client-side silence detection (tap-mode auto-stop):
// null when no mic analyser is running, so callers can fall back.
export function getMicLevel() {
  if (!micAnalyser) return null;
  return levelFrom(micAnalyser);
}

function measure(analyser, acc) {
  acc.level = Math.max(acc.level, levelFrom(analyser));
  const [low, mid, high] = bandsFrom(analyser);
  acc.low = Math.max(acc.low, low);
  acc.mid = Math.max(acc.mid, mid);
  acc.high = Math.max(acc.high, high);
}

function loop() {
  const acc = { level: 0, low: 0, mid: 0, high: 0 };
  if (micAnalyser) measure(micAnalyser, acc);
  for (const analyser of activeElementAnalysers) {
    measure(analyser, acc);
  }
  setAudioLevel(acc.level);
  setAudioBands(acc.low, acc.mid, acc.high);
  setWaveformLevel(acc.level);
  if (micAnalyser || activeElementAnalysers.size > 0) {
    rafId = requestAnimationFrame(loop);
  } else {
    rafId = null;
    setAudioLevel(0);
    setAudioBands(0, 0, 0);
    setWaveformLevel(0);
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
    setAudioBands(0, 0, 0);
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
      setAudioBands(0, 0, 0);
    }
  };
  audio.addEventListener('ended', release, { once: true });
  audio.addEventListener('error', release, { once: true });
  ensureLoop();
  return true;
}
