// Audio I/O: push-to-talk voice commands (sub-project D, v1).
// Hold SPACE → record mic → local STT (/api/stt/transcribe) → transcript in
// the Audio I/O panel → fuzzy-match a Command Deck intent → confirm chip
// clicks the deck button (deck.js owns the run lifecycle). ESC cancels.
// Privacy: mic tracks are stopped after every capture; audio goes only to
// the local server's local whisper; dictated notes persist only when requested.

import { pulse, setCoreState } from './core.js';
import { watchMicStream, stopMicWatch, watchAckAudio } from './audioReactive.js';
import { executeVoiceCommand, matchVoiceCommand } from './voiceCommands.js';

const STATS_URL = '/api/stt/stats';
const TRANSCRIBE_URL = '/api/stt/transcribe';
const VAD_PROBE_URL = '/api/stt/vad-probe';
const TTS_STATS_URL = '/api/tts/stats';
const TTS_SYNTH_URL = '/api/tts/synthesize';
const NOTE_CAPTURE_URL = '/api/notes';
const DICTATION_TRIGGERS = ['note', 'capture', 'remember'];
const NOTE_TITLE_MAX_CHARS = 60;
const MIN_CAPTURE_MS = 300;
const RESULT_RESET_MS = 2600;
const TAP_TOGGLE_MAX_MS = 250;
const VAD_CHUNK_MS = 400;
const TAP_SILENT_PROBES_TO_STOP = 3;
const TAP_FALLBACK_MAX_MS = 8000;
const COMMAND_ACKS = new Map([
  ['open code', 'code open'],
  ['close code', 'code closed'],
  ['open terminal', 'terminal open'],
  ['close terminal', 'terminal closed'],
  ['focused mode', 'focused mode'],
  ['theme cyan', 'cyan theme'],
  ['theme classic', 'classic theme'],
  ['market brief', 'market brief']
]);

const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');

const refs = {
  panel: document.getElementById('audio-panel'),
  tag: document.getElementById('audio-tag'),
  waveform: document.getElementById('audio-waveform'),
  voiceStatus: document.getElementById('voice-status'),
  result: document.getElementById('voice-result'),
  resultText: document.getElementById('voice-result-text'),
  resultAction: document.getElementById('voice-result-action'),
  deckGrid: document.getElementById('deck-grid')
};

const state = {
  available: false,
  recorder: null,
  stream: null,
  chunks: [],
  recordingStartedAt: 0,
  spaceHeld: false,
  spacePressedAt: 0,
  cancelled: false,
  busy: false,
  matchedButton: null,
  resetTimer: 0,
  recordingMode: 'hold',
  tapListening: false,
  pendingTapMode: false,
  tapStopping: false,
  tapSilentProbes: 0,
  tapHeardSpeech: false,
  tapFallback: false,
  tapFallbackStartedAt: 0,
  tapChunkTimer: 0,
  tapFallbackStopTimer: 0,
  tapFallbackCountdownTimer: 0,
  vadProbeChain: Promise.resolve(),
  ttsAvailable: false,
  ttsChecked: false
};

function setVoiceStatus(text) {
  if (refs.voiceStatus) refs.voiceStatus.textContent = text;
}

function setVoiceStatusWithLatency(status, latencyMs, engine) {
  const engineLabel = engine ? ` · ${engine}` : '';
  setVoiceStatus(`${status} · ${(latencyMs / 1000).toFixed(1)}s${engineLabel}`);
}

function ackPhraseForCommand(command) {
  return COMMAND_ACKS.get(command?.phrase) || normalize(command?.label || '');
}

async function ensureTtsAvailable() {
  if (state.ttsChecked) return state.ttsAvailable;
  state.ttsChecked = true;
  try {
    const response = await fetch(TTS_STATS_URL, { credentials: 'same-origin' });
    const stats = response.ok ? await response.json() : {};
    state.ttsAvailable = Boolean(stats.available);
  } catch (_) {
    state.ttsAvailable = false;
  }
  return state.ttsAvailable;
}

async function speakAck(phrase) {
  const clean = String(phrase || '').trim();
  if (!clean) return;
  try {
    if (!(await ensureTtsAvailable())) return;
    const response = await fetch(TTS_SYNTH_URL, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: phrase })
    });
    if (!response.ok) {
      if (response.status === 503) state.ttsAvailable = false;
      return;
    }
    const audioBlob = await response.blob();
    const audioUrl = URL.createObjectURL(audioBlob);
    const audio = new Audio(audioUrl);
    watchAckAudio(audio);
    const revoke = () => URL.revokeObjectURL(audioUrl);
    audio.addEventListener('ended', revoke, { once: true });
    audio.addEventListener('error', revoke, { once: true });
    audio.play().catch(() => {
      revoke();
    });
  } catch (_) {}
}

function setTag(text) {
  if (refs.tag) refs.tag.textContent = text;
}

function setWaveLive(live) {
  if (!refs.waveform) return;
  refs.waveform.classList.toggle('is-live', live && !reducedMotionQuery.matches);
}

function clearResetTimer() {
  if (state.resetTimer) {
    window.clearTimeout(state.resetTimer);
    state.resetTimer = 0;
  }
}

function clearTapTimers() {
  if (state.tapChunkTimer) {
    window.clearInterval(state.tapChunkTimer);
    state.tapChunkTimer = 0;
  }
  if (state.tapFallbackStopTimer) {
    window.clearTimeout(state.tapFallbackStopTimer);
    state.tapFallbackStopTimer = 0;
  }
  if (state.tapFallbackCountdownTimer) {
    window.clearInterval(state.tapFallbackCountdownTimer);
    state.tapFallbackCountdownTimer = 0;
  }
}

function requestTapChunk() {
  if (!state.recorder || state.recorder.state !== 'recording') return;
  try {
    state.recorder.requestData();
  } catch (_) {}
}

function updateTapFallbackCountdown() {
  const elapsedMs = performance.now() - state.tapFallbackStartedAt;
  const remainingSeconds = Math.max(0, Math.ceil((TAP_FALLBACK_MAX_MS - elapsedMs) / 1000));
  setVoiceStatus(`LISTENING · auto ${remainingSeconds}s`);
}

function activateTapFallback() {
  if (!state.tapListening || state.tapFallback || state.tapStopping) return;
  if (state.tapChunkTimer) {
    window.clearInterval(state.tapChunkTimer);
    state.tapChunkTimer = 0;
  }
  state.tapFallback = true;
  state.tapFallbackStartedAt = performance.now();
  updateTapFallbackCountdown();
  state.tapFallbackCountdownTimer = window.setInterval(updateTapFallbackCountdown, 250);
  state.tapFallbackStopTimer = window.setTimeout(() => {
    if (state.recorder && state.tapListening) stopRecording(false);
  }, TAP_FALLBACK_MAX_MS);
}

function activateTapMode() {
  if (!state.recorder || state.tapListening) return;
  clearTapTimers();
  state.recordingMode = 'tap';
  state.tapListening = true;
  state.pendingTapMode = false;
  state.tapStopping = false;
  state.tapSilentProbes = 0;
  state.tapHeardSpeech = false;
  state.tapFallback = false;
  state.tapFallbackStartedAt = 0;
  state.vadProbeChain = Promise.resolve();
  setVoiceStatus('LISTENING · auto');
  requestTapChunk();
  state.tapChunkTimer = window.setInterval(requestTapChunk, VAD_CHUNK_MS);
}

function queueVadProbe(blob) {
  if (!blob || blob.size === 0 || state.tapStopping || state.tapFallback) return;
  state.vadProbeChain = state.vadProbeChain
    .then(() => probeVadChunk(blob))
    .catch(() => {
      activateTapFallback();
    });
}

async function probeVadChunk(blob) {
  if (!state.tapListening || state.tapStopping || state.tapFallback) return;
  const form = new FormData();
  form.append('file', blob, 'vad-chunk.webm');
  const response = await fetch(VAD_PROBE_URL, {
    method: 'POST',
    credentials: 'same-origin',
    body: form
  });
  if (!state.tapListening || state.tapStopping || state.tapFallback) return;
  if (!response.ok) {
    activateTapFallback();
    return;
  }
  const payload = await response.json();
  if (!state.tapListening || state.tapStopping || state.tapFallback) return;
  if (Boolean(payload.speech)) {
    state.tapHeardSpeech = true;
    state.tapSilentProbes = 0;
  } else if (state.tapHeardSpeech) {
    state.tapSilentProbes += 1;
  }
  if (state.tapHeardSpeech && state.tapSilentProbes >= TAP_SILENT_PROBES_TO_STOP && state.recorder) {
    stopRecording(false);
  }
}

function resetSoon() {
  clearResetTimer();
  state.resetTimer = window.setTimeout(() => {
    hideResult();
    setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
  }, RESULT_RESET_MS);
}

function hideResult() {
  if (refs.result) refs.result.hidden = true;
  state.matchedButton = null;
}

function showResult(transcript, matchedButton) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  clearResetTimer();
  refs.resultText.textContent = `“${transcript}”`;
  state.matchedButton = matchedButton || null;
  if (matchedButton) {
    const label = (matchedButton.dataset.intentLabel || matchedButton.textContent).trim();
    refs.resultAction.textContent = `RUN ${label.replace(/^•\s*/, '')} ⏎`;
    refs.resultAction.hidden = false;
  } else {
    refs.resultAction.textContent = 'NO MATCHING INTENT';
    refs.resultAction.hidden = false;
    refs.resultAction.disabled = true;
  }
  refs.resultAction.disabled = !matchedButton;
  refs.result.hidden = false;
  if (!matchedButton) resetSoon();
}

function showCommandResult(command) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  clearResetTimer();
  refs.resultText.textContent = `⌁ ${command.label}`;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
  resetSoon();
}

function showDictationResult() {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  clearResetTimer();
  refs.resultText.textContent = '✎ CAPTURED';
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
  resetSoon();
}

function normalize(text) {
  return String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9 ]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function titleFromDictation(content) {
  const clean = String(content || '').trim();
  if (clean.length <= NOTE_TITLE_MAX_CHARS) return clean;
  const head = clean.slice(0, NOTE_TITLE_MAX_CHARS).trimEnd();
  const boundary = head.lastIndexOf(' ');
  return (boundary > 0 ? head.slice(0, boundary) : head).trim();
}

function parseDictatedNote(transcript) {
  const raw = String(transcript || '').trim();
  const spoken = normalize(raw);
  if (!spoken) return null;
  const [trigger, ...words] = spoken.split(' ');
  if (!DICTATION_TRIGGERS.includes(trigger) || words.length === 0) return null;
  const rawTrigger = raw.match(/^[^a-z0-9]*([a-z0-9]+)([\s\S]*)$/i);
  if (!rawTrigger || normalize(rawTrigger[1]) !== trigger) return null;
  const remainder = rawTrigger[2].replace(/^[^a-z0-9]+/i, '').trim();
  if (!remainder) return null;
  return { content: remainder, title: titleFromDictation(remainder) };
}

async function captureDictatedNote(dictatedNote) {
  try {
    const response = await fetch(NOTE_CAPTURE_URL, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: dictatedNote.title,
        content: dictatedNote.content,
        source: 'voice'
      })
    });
    return response.ok;
  } catch (_) {
    return false;
  }
}

function matchIntent(transcript) {
  if (!refs.deckGrid) return null;
  const spoken = normalize(transcript);
  if (!spoken) return null;
  let best = null;
  let bestScore = 0;
  for (const button of refs.deckGrid.querySelectorAll('.intent-button')) {
    const label = normalize(button.dataset.intentLabel || button.textContent);
    if (!label) continue;
    const words = label.split(' ');
    const hits = words.filter((w) => spoken.includes(w)).length;
    const score = hits / words.length;
    if (score > bestScore) {
      bestScore = score;
      best = button;
    }
  }
  return bestScore >= 0.99 ? best : null; // every label word must be heard
}

function confirmMatched() {
  const button = state.matchedButton;
  if (!button) return;
  hideResult();
  setVoiceStatus('DISPATCHED');
  resetSoon();
  button.click();
}

function stopTracks() {
  stopMicWatch();
  if (state.stream) {
    for (const track of state.stream.getTracks()) track.stop();
    state.stream = null;
  }
}

async function startRecording() {
  if (state.busy || state.recorder) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    state.pendingTapMode = false;
    state.spaceHeld = false;
    setVoiceStatus('NO MIC API');
    return;
  }
  hideResult();
  clearResetTimer();
  clearTapTimers();
  state.cancelled = false;
  state.recordingMode = 'hold';
  state.tapListening = false;
  state.tapStopping = false;
  state.tapSilentProbes = 0;
  state.tapHeardSpeech = false;
  state.tapFallback = false;
  state.vadProbeChain = Promise.resolve();
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (_) {
    state.pendingTapMode = false;
    state.spaceHeld = false;
    setVoiceStatus('MIC DENIED');
    return;
  }
  // The key may have been released while the permission prompt was up.
  if (!state.spaceHeld && !state.pendingTapMode) {
    stopTracks();
    return;
  }
  watchMicStream(state.stream);
  state.chunks = [];
  state.recorder = new MediaRecorder(state.stream);
  state.recorder.addEventListener('dataavailable', (event) => {
    if (event.data && event.data.size > 0) {
      state.chunks.push(event.data);
      if (state.recordingMode === 'tap') queueVadProbe(event.data);
    }
  });
  state.recorder.addEventListener('stop', onRecorderStop);
  state.recorder.start();
  state.recordingStartedAt = performance.now();
  setTag('VOICE.LIVE');
  setWaveLive(true);
  setCoreState('listening');
  if (state.pendingTapMode) {
    activateTapMode();
  } else {
    setVoiceStatus('LISTENING');
  }
}

function stopRecording(cancelled) {
  state.cancelled = Boolean(cancelled);
  state.tapStopping = true;
  state.pendingTapMode = false;
  clearTapTimers();
  if (state.recorder && state.recorder.state !== 'inactive') {
    state.recorder.stop();
  } else {
    stopTracks();
  }
}

async function onRecorderStop() {
  clearTapTimers();
  const durationMs = performance.now() - state.recordingStartedAt;
  const blob = new Blob(state.chunks, { type: state.recorder?.mimeType || 'audio/webm' });
  state.recorder = null;
  state.chunks = [];
  state.recordingMode = 'hold';
  state.tapListening = false;
  state.pendingTapMode = false;
  state.tapStopping = false;
  state.tapSilentProbes = 0;
  state.tapHeardSpeech = false;
  state.tapFallback = false;
  state.vadProbeChain = Promise.resolve();
  stopTracks();
  setWaveLive(false);
  setTag(state.available ? 'VOICE.READY' : 'VOICE.STANDBY');
  setCoreState('idle');

  if (state.cancelled || durationMs < MIN_CAPTURE_MS || blob.size === 0) {
    setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
    return;
  }

  state.busy = true;
  setVoiceStatus('TRANSCRIBING');
  setCoreState('thinking');
  try {
    const form = new FormData();
    form.append('file', blob, 'voice.webm');
    const transcribeStartedAt = performance.now();
    const response = await fetch(TRANSCRIBE_URL, {
      method: 'POST',
      credentials: 'same-origin',
      body: form
    });
    const latencyMs = performance.now() - transcribeStartedAt;
    if (!response.ok) {
      setVoiceStatus(response.status === 503 ? 'OFFLINE' : 'STT ERROR');
      resetSoon();
      return;
    }
    const payload = await response.json();
    const transcript = String(payload.text || '').trim();
    if (!transcript) {
      setVoiceStatus('NOTHING HEARD');
      resetSoon();
      return;
    }
    const dictatedNote = parseDictatedNote(transcript);
    if (dictatedNote) {
      const captured = await captureDictatedNote(dictatedNote);
      if (captured) {
        setVoiceStatusWithLatency('CAPTURED', performance.now() - transcribeStartedAt, payload.engine);
        flashCoreExecuting();
        showDictationResult();
        speakAck('captured');
      } else {
        setVoiceStatus('CAPTURE FAILED');
        resetSoon();
      }
      return;
    }
    const voiceCommand = matchVoiceCommand(transcript);
    if (voiceCommand) {
      executeVoiceCommand(voiceCommand);
      setVoiceStatusWithLatency('COMMAND', latencyMs, payload.engine);
      flashCoreExecuting();
      showCommandResult(voiceCommand);
      speakAck(ackPhraseForCommand(voiceCommand));
      return;
    }
    setVoiceStatusWithLatency('HEARD', latencyMs, payload.engine);
    showResult(transcript, matchIntent(transcript));
  } catch (_) {
    setVoiceStatus('STT ERROR');
    resetSoon();
  } finally {
    state.busy = false;
    // 'executing' flashes above settle back on their own; anything else
    // (plain transcript, errors) returns the orb to idle here.
    if (!state.coreFlashTimer) setCoreState('idle');
  }
}

// Feature 5 seam: voice actions land visibly on the core orb — same pulse
// pattern wire.js uses for run completion (triggerCoreCompletion).
function flashCoreExecuting() {
  window.clearTimeout(state.coreFlashTimer);
  pulse();
  setCoreState('executing');
  state.coreFlashTimer = window.setTimeout(() => {
    state.coreFlashTimer = null;
    setCoreState('idle');
  }, 900);
}

function keyTargetIsTypable(target) {
  if (!(target instanceof Element)) return false;
  if (target.closest('input, textarea, select, [contenteditable="true"]')) return true;
  // xterm owns its keystrokes when the terminal panel has focus
  if (target.closest('.term-xterm')) return true;
  // the CODE workspace owns all keys while open (editor, tree, commit box)
  const codePanel = document.getElementById('code-panel');
  if (codePanel && !codePanel.hidden) return true;
  return false;
}

function onKeyDown(event) {
  if (
    event.code === 'Enter' && state.matchedButton && !refs.result?.hidden
    && !keyTargetIsTypable(event.target)
  ) {
    event.preventDefault();
    confirmMatched();
    return;
  }
  if (event.code === 'Escape') {
    if (state.recorder) {
      stopRecording(true);
      setVoiceStatus('CANCELLED');
      resetSoon();
    } else if (refs.result && !refs.result.hidden) {
      hideResult();
      setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
    }
    return;
  }
  if (event.code !== 'Space' || event.repeat) return;
  if (keyTargetIsTypable(event.target)) return;
  if (state.tapListening && state.recorder) {
    event.preventDefault();
    state.spaceHeld = true;
    state.spacePressedAt = performance.now();
    return;
  }
  if (!state.available) {
    setVoiceStatus('OFFLINE');
    return;
  }
  event.preventDefault();
  state.spaceHeld = true;
  startRecording();
  state.spacePressedAt = performance.now();
  state.pendingTapMode = false;
}

function onKeyUp(event) {
  if (event.code !== 'Space') return;
  if (!state.spaceHeld) return;
  const pressMs = performance.now() - state.spacePressedAt;
  state.spaceHeld = false;
  if (state.tapListening && state.recorder) {
    event.preventDefault();
    stopRecording(false);
    return;
  }
  if (pressMs <= TAP_TOGGLE_MAX_MS) {
    event.preventDefault();
    if (state.recorder) {
      activateTapMode();
    } else {
      state.pendingTapMode = true;
    }
    return;
  }
  if (state.recorder) {
    event.preventDefault();
    stopRecording(false);
  }
}

async function initVoice() {
  if (!refs.panel) return;
  if (refs.resultAction) {
    refs.resultAction.addEventListener('click', confirmMatched);
  }
  document.addEventListener('keydown', onKeyDown);
  document.addEventListener('keyup', onKeyUp);
  window.addEventListener('beforeunload', stopTracks);

  try {
    const response = await fetch(STATS_URL, { credentials: 'same-origin' });
    const stats = response.ok ? await response.json() : {};
    state.available = Boolean(stats.available);
  } catch (_) {
    state.available = false;
  }
  setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
  setTag(state.available ? 'VOICE.READY' : 'VOICE.STANDBY');
}

initVoice();
