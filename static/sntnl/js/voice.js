// Audio I/O: push-to-talk voice commands (sub-project D, v1).
// Hold SPACE → record mic → local STT (/api/stt/transcribe) → transcript in
// the Audio I/O panel → fuzzy-match a Command Deck intent → confirm chip
// clicks the deck button (deck.js owns the run lifecycle). ESC cancels.
// Privacy: mic tracks are stopped after every capture; audio goes only to
// the local server's local whisper; dictated notes persist only when requested.

import { pulse, setCoreState } from './core.js';
import { watchMicStream, stopMicWatch, watchAckAudio, getMicLevel } from './audioReactive.js';
import { executeVoiceCommand, matchVoiceCommand } from './voiceCommands.js';

const STATS_URL = '/api/stt/stats';
const TRANSCRIBE_URL = '/api/stt/transcribe';
const VAD_PROBE_URL = '/api/stt/vad-probe';
const TTS_STATS_URL = '/api/tts/stats';
const TTS_SYNTH_URL = '/api/tts/synthesize';
const NOTE_CAPTURE_URL = '/api/notes';
const CONVERSE_URL = '/api/sntnl/converse';
const CONVERSE_RESET_MS = 9000;
const DICTATION_TRIGGERS = ['note', 'capture', 'remember'];
const NOTE_TITLE_MAX_CHARS = 60;
const MIN_CAPTURE_MS = 300;
const RESULT_RESET_MS = 2600;
const TAP_TOGGLE_MAX_MS = 250;
const VAD_CHUNK_MS = 400;
const VAD_LEVEL_THRESHOLD = 0.08;
const STREAM_FINAL_TIMEOUT_MS = 4000;
// A filtering proxy/tunnel hop can complete the server-side upgrade but never
// deliver the 101 back — the socket then sits in CONNECTING forever while
// frames queue into it. Give up early so the POST fallback fires fast.
const STREAM_CONNECT_TIMEOUT_MS = 1500;
const TAP_SILENT_PROBES_TO_STOP = 3;
const TAP_FALLBACK_MAX_MS = 8000;
const DEFAULT_VOICE_HOTKEY = 'Space';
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
  hotkeyHint: document.getElementById('voice-hotkey-hint'),
  result: document.getElementById('voice-result'),
  resultText: document.getElementById('voice-result-text'),
  resultAction: document.getElementById('voice-result-action'),
  deckGrid: document.getElementById('deck-grid')
};

const state = {
  available: false,
  recorder: null,
  stream: null,
  streamingAvailable: false,
  streamSocket: null,
  streamPendingFrames: [],
  streamFinalPromise: null,
  streamFinalResolve: null,
  streamFinalPayload: null,
  streamFailed: false,
  streamConnectTimer: 0,
  streamDebug: null,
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
  holdChunkTimer: 0,
  tapFallbackStopTimer: 0,
  tapFallbackCountdownTimer: 0,
  vadProbeChain: Promise.resolve(),
  captureTarget: null,
  ttsAvailable: false,
  ttsChecked: false
};

const voicePrefs = {
  hotkey: DEFAULT_VOICE_HOTKEY,
  toggle: false,
  deviceId: ''
};

function formatVoiceHotkey(code) {
  if (code === 'Space') return 'SPACE';
  if (code.startsWith('Key') && code.length === 4) return code.slice(3).toUpperCase();
  if (code.startsWith('Digit') && code.length === 6) return code.slice(5);
  return code.replace(/([a-z])([A-Z])/g, '$1 $2').toUpperCase();
}

function updateVoiceHotkeyHint() {
  if (!refs.hotkeyHint) return;
  const hotkeyLabel = formatVoiceHotkey(voicePrefs.hotkey);
  refs.hotkeyHint.textContent = voicePrefs.toggle
    ? `${hotkeyLabel} TO TOGGLE`
    : `HOLD ${hotkeyLabel} TO TALK`;
}

export function applyVoicePrefs({ hotkey, toggle, deviceId } = {}) {
  const normalizedHotkey = String(hotkey || '').trim();
  voicePrefs.hotkey = normalizedHotkey || DEFAULT_VOICE_HOTKEY;
  voicePrefs.toggle = Boolean(toggle);
  voicePrefs.deviceId = String(deviceId || '');
  updateVoiceHotkeyHint();
}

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

function clearHoldChunkTimer() {
  if (state.holdChunkTimer) {
    window.clearInterval(state.holdChunkTimer);
    state.holdChunkTimer = 0;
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
  clearHoldChunkTimer();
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

function handleVadVerdict(speech) {
  if (!state.tapListening || state.tapStopping || state.tapFallback) return;
  if (speech) {
    state.tapHeardSpeech = true;
    state.tapSilentProbes = 0;
  } else if (state.tapHeardSpeech) {
    state.tapSilentProbes += 1;
  }
  if (state.tapHeardSpeech && state.tapSilentProbes >= TAP_SILENT_PROBES_TO_STOP && state.recorder) {
    stopRecording(false);
  }
}

function queueVadProbe(blob) {
  if (!blob || blob.size === 0 || state.tapStopping || state.tapFallback) return;
  // Prefer the local analyser (always running while the mic is live): zero
  // server calls and it decodes nothing — the server probe choked on
  // headerless MediaRecorder continuation chunks and degraded to AUTO 8S.
  const level = getMicLevel();
  if (level !== null) {
    handleVadVerdict(level > VAD_LEVEL_THRESHOLD);
    return;
  }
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
  handleVadVerdict(Boolean(payload.speech));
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

function showStreamingPartial(partialText) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  const partial = String(partialText || '').trim();
  if (!partial) return;
  clearResetTimer();
  refs.resultText.textContent = `“${partial}”`;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
}

function clearStreamConnectTimer() {
  if (state.streamConnectTimer) {
    window.clearTimeout(state.streamConnectTimer);
    state.streamConnectTimer = 0;
  }
}

function closeStreamSocket() {
  clearStreamConnectTimer();
  const socket = state.streamSocket;
  state.streamSocket = null;
  if (!socket) return;
  try {
    if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
      socket.close();
    }
  } catch (_) {}
}

function resetStreamSession() {
  closeStreamSocket();
  state.streamPendingFrames = [];
  state.streamFinalPromise = null;
  state.streamFinalResolve = null;
  state.streamFinalPayload = null;
  state.streamFailed = false;
}

function markStreamFailed(reason) {
  if (state.streamFinalPayload || state.streamFailed) return;
  state.streamFailed = true;
  clearStreamConnectTimer();
  if (state.streamDebug) state.streamDebug.failReason = reason || 'unknown';
  // Deliberately console-visible: streaming degrading to the buffered POST
  // path is otherwise invisible to the operator.
  console.info('[voice] streaming unavailable, using buffered fallback:', reason || 'unknown');
  const resolve = state.streamFinalResolve;
  state.streamFinalResolve = null;
  if (resolve) resolve(null);
}

function resolveStreamFinal(payload) {
  if (state.streamFailed || state.streamFinalPayload) return;
  const finalPayload = {
    text: String(payload.text || ''),
    engine: '4070'
  };
  state.streamFinalPayload = finalPayload;
  const resolve = state.streamFinalResolve;
  state.streamFinalResolve = null;
  if (resolve) resolve(finalPayload);
}

function flushStreamPendingFrames() {
  if (!state.streamSocket || state.streamSocket.readyState !== WebSocket.OPEN || state.streamFailed) return;
  const frames = state.streamPendingFrames.splice(0);
  for (const frame of frames) {
    try {
      state.streamSocket.send(frame);
      if (state.streamDebug) state.streamDebug.framesSent += 1;
    } catch (_) {
      markStreamFailed('send failed while flushing queued frames');
      return;
    }
  }
}

function openStreamSocket() {
  if (!state.streamingAvailable || typeof WebSocket === 'undefined') return;
  resetStreamSession();
  state.streamFinalPromise = new Promise((resolve) => {
    state.streamFinalResolve = resolve;
  });
  try {
    const socket = new WebSocket('/api/stt/stream');
    state.streamSocket = socket;
    state.streamDebug = {
      openedAt: Date.now(),
      connected: false,
      framesSent: 0,
      messagesReceived: 0,
      failReason: null
    };
    window.sntnlVoiceStream = state.streamDebug;
    state.streamConnectTimer = window.setTimeout(() => {
      state.streamConnectTimer = 0;
      if (state.streamSocket === socket && socket.readyState === WebSocket.CONNECTING) {
        markStreamFailed(`socket still CONNECTING after ${STREAM_CONNECT_TIMEOUT_MS}ms — proxy/tunnel likely swallowing the upgrade`);
        try { socket.close(); } catch (_) {}
      }
    }, STREAM_CONNECT_TIMEOUT_MS);
    socket.addEventListener('open', () => {
      if (state.streamSocket !== socket) return;
      clearStreamConnectTimer();
      if (state.streamDebug) state.streamDebug.connected = true;
      flushStreamPendingFrames();
    });
    socket.addEventListener('message', (event) => {
      if (state.streamSocket !== socket) return;
      if (state.streamDebug) state.streamDebug.messagesReceived += 1;
      let payload = null;
      try {
        payload = JSON.parse(event.data);
      } catch (_) {
        return;
      }
      if (!payload || typeof payload !== 'object') return;
      if (payload.type === 'partial') {
        showStreamingPartial(payload.text);
      }
      if (payload.type === 'final') {
        resolveStreamFinal(payload);
      }
    });
    socket.addEventListener('error', () => {
      if (state.streamSocket === socket) markStreamFailed('socket error');
    });
    socket.addEventListener('close', (event) => {
      if (state.streamSocket === socket) {
        if (!state.streamFinalPayload) markStreamFailed(`socket closed (code ${event.code}) before final`);
      }
    });
  } catch (err) {
    markStreamFailed(`WebSocket constructor failed: ${err}`);
  }
}

function sendStreamEnd() {
  if (!state.streamSocket || state.streamFailed || !state.streamFinalPromise) return null;
  const endFrame = JSON.stringify({ type: 'end' });
  try {
    if (state.streamSocket.readyState === WebSocket.OPEN) {
      state.streamSocket.send(JSON.stringify({ type: 'end' }));
    } else if (state.streamSocket.readyState === WebSocket.CONNECTING) {
      state.streamPendingFrames.push(endFrame);
    } else {
      markStreamFailed('socket not open at end-of-utterance');
    }
  } catch (_) {
    markStreamFailed('end frame send failed');
  }
  return state.streamFinalPromise;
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

function showCommandResult(command, capture = null) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  clearResetTimer();
  const suffix = capture ? ` · ${capture}` : '';
  refs.resultText.textContent = `⌁ ${command.label}${suffix}`;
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

function handleCommandRunResult(commandResult, voiceCommand) {
  if (!voiceCommand.capture) return;
  Promise.resolve(commandResult)
    .then((result) => {
      if (result?.ok === false && result.label) {
        setVoiceStatus(result.label);
        showCommandResult({ label: result.label });
      }
      if (result?.ack) speakAck(result.ack);
    })
    .catch(() => {
      setVoiceStatus('NO MODEL CONNECTED');
      showCommandResult({ label: 'NO MODEL CONNECTED' });
      speakAck('no model connected');
    });
}

function voiceAudioConstraints() {
  if (!voicePrefs.deviceId) return { audio: true };
  return { audio: { deviceId: { exact: voicePrefs.deviceId } } };
}

async function getVoiceMediaStream() {
  try {
    return await navigator.mediaDevices.getUserMedia(voiceAudioConstraints());
  } catch (error) {
    if (!voicePrefs.deviceId) throw error;
    return navigator.mediaDevices.getUserMedia({ audio: true });
  }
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
  clearHoldChunkTimer();
  resetStreamSession();
  state.cancelled = false;
  state.recordingMode = 'hold';
  state.tapListening = false;
  state.tapStopping = false;
  state.tapSilentProbes = 0;
  state.tapHeardSpeech = false;
  state.tapFallback = false;
  state.vadProbeChain = Promise.resolve();
  try {
    if (voicePrefs.deviceId) {
      state.stream = await getVoiceMediaStream();
    } else {
      state.stream = await navigator.mediaDevices.getUserMedia(voiceAudioConstraints());
    }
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
      if (state.streamSocket && !state.streamFailed) {
        try {
          if (state.streamSocket.readyState === WebSocket.OPEN) {
            state.streamSocket.send(event.data);
            if (state.streamDebug) state.streamDebug.framesSent += 1;
          } else if (state.streamSocket.readyState === WebSocket.CONNECTING) {
            state.streamPendingFrames.push(event.data);
          } else {
            markStreamFailed('socket not open at chunk time');
          }
        } catch (_) {
          markStreamFailed('chunk send failed');
        }
      }
      if (state.recordingMode === 'tap') queueVadProbe(event.data);
    }
  });
  state.recorder.addEventListener('stop', onRecorderStop);
  openStreamSocket();
  state.recorder.start();
  state.recordingStartedAt = performance.now();
  setTag('VOICE.LIVE');
  setWaveLive(true);
  setCoreState('listening');
  if (state.pendingTapMode) {
    activateTapMode();
  } else {
    setVoiceStatus('LISTENING');
    if (state.streamFinalPromise) {
      requestTapChunk();
      state.holdChunkTimer = window.setInterval(requestTapChunk, VAD_CHUNK_MS);
    }
  }
}

function stopRecording(cancelled) {
  state.cancelled = Boolean(cancelled);
  state.tapStopping = true;
  state.pendingTapMode = false;
  clearTapTimers();
  clearHoldChunkTimer();
  if (state.recorder && state.recorder.state !== 'inactive') {
    state.recorder.stop();
  } else {
    stopTracks();
  }
}

async function handleTranscriptionPayload(payload, transcribeStartedAt, latencyMs) {
  const transcript = String(payload.text || '').trim();
  if (!transcript) {
    state.captureTarget = null;
    setVoiceStatus('NOTHING HEARD');
    resetSoon();
    return;
  }
  // Dictate-into-surface takes the RAW transcript — no command matching.
  if (state.captureTarget) {
    const target = state.captureTarget;
    state.captureTarget = null;
    deliverDictation(target, transcript);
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
  if (voiceCommand && voiceCommand.command.say) {
    // Hardcoded reply: no LLM, no THINKING state — speak as soon as the
    // transcript matches. TTS output is cached server-side, so repeats
    // start near-instantly.
    setVoiceStatusWithLatency('COMMAND', latencyMs, payload.engine);
    flashCoreExecuting();
    showConverseReply(voiceCommand.command.say);
    speakAck(voiceCommand.command.say);
    return;
  }
  if (voiceCommand) {
    const commandResult = executeVoiceCommand(voiceCommand);
    setVoiceStatusWithLatency('COMMAND', latencyMs, payload.engine);
    flashCoreExecuting();
    showCommandResult(voiceCommand.command, voiceCommand.capture);
    if (voiceCommand.capture) {
      handleCommandRunResult(commandResult, voiceCommand);
    } else {
      speakAck(ackPhraseForCommand(voiceCommand.command));
    }
    return;
  }
  setVoiceStatusWithLatency('HEARD', latencyMs, payload.engine);
  const intentButton = matchIntent(transcript);
  if (intentButton) {
    showResult(transcript, intentButton);
    return;
  }
  // No command, no dictation, no intent: talk to him. Unmatched speech goes
  // to the LOCAL model (operator 2026-07-07) and the reply is spoken.
  showResult(transcript, null);
  converse(transcript);
}

async function converse(text) {
  setCoreState('thinking');
  setVoiceStatus('THINKING');
  try {
    const response = await fetch(CONVERSE_URL, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text })
    });
    if (!response.ok) {
      setVoiceStatus(response.status === 503 ? 'NO LOCAL MODEL' : 'BRAIN ERROR');
      resetSoon();
      return;
    }
    const payload = await response.json();
    const reply = String(payload.text || '').trim();
    if (!reply) {
      setVoiceStatus('NO REPLY');
      resetSoon();
      return;
    }
    flashCoreExecuting();
    showConverseReply(reply);
    speakAck(reply);
    setVoiceStatus('SPOKE');
  } catch (_) {
    setVoiceStatus('BRAIN ERROR');
    resetSoon();
  } finally {
    if (!state.coreFlashTimer) setCoreState('idle');
  }
}

function showConverseReply(reply) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  clearResetTimer();
  refs.resultText.textContent = reply;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
  // Replies linger longer than command echoes — they carry content.
  state.resetTimer = window.setTimeout(() => {
    hideResult();
    setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
  }, CONVERSE_RESET_MS);
}

async function onRecorderStop() {
  clearTapTimers();
  clearHoldChunkTimer();
  const durationMs = performance.now() - state.recordingStartedAt;
  const blob = new Blob(state.chunks, { type: state.recorder?.mimeType || 'audio/webm' });
  state.recorder = null;
  state.chunks = [];
  state.spaceHeld = false;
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

  if (state.cancelled || durationMs < MIN_CAPTURE_MS || blob.size === 0) {
    // Nothing to transcribe — only now does the orb relax home.
    setCoreState('idle');
    resetStreamSession();
    setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
    return;
  }

  const streamFinalPromise = sendStreamEnd();
  state.busy = true;
  setVoiceStatus('TRANSCRIBING');
  // Straight listening→thinking: an idle blip here made the orb start its
  // slow exhale and snap back in ("bounces in then out") on every release.
  setCoreState('thinking');
  try {
    const transcribeStartedAt = performance.now();
    if (streamFinalPromise) {
      // Watchdog: a black-holed tunnel emits neither final nor close — never
      // hang the utterance on it; time out and use the buffered POST path.
      const streamPayload = await Promise.race([
        streamFinalPromise,
        new Promise((resolve) => window.setTimeout(() => resolve(null), STREAM_FINAL_TIMEOUT_MS))
      ]);
      if (!streamPayload) markStreamFailed('final watchdog expired');
      if (streamPayload) {
        const latencyMs = performance.now() - transcribeStartedAt;
        await handleTranscriptionPayload(streamPayload, transcribeStartedAt, latencyMs);
        return;
      }
    }

    const form = new FormData();
    form.append('file', blob, 'voice.webm');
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
    await handleTranscriptionPayload(payload, transcribeStartedAt, latencyMs);
  } catch (_) {
    setVoiceStatus('STT ERROR');
    resetSoon();
  } finally {
    resetStreamSession();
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

function isConfiguredVoiceHotkey(event) {
  return event.code === voicePrefs.hotkey;
}

// Dictate-into-surface (operator 2026-07-07): Ctrl+hotkey works even where
// the plain hotkey is locked out (terminal, CODE editor) and routes the raw
// transcript into the focused surface instead of the command pipeline.
// Generalized same date: any focused editable (chat boxes, panel inputs,
// contenteditables) is a dictation target — xterm and CodeMirror keep their
// dedicated seams because raw insertion would corrupt their internal state.
const _DICTATION_INPUT_SELECTOR =
  'input:not([type]), input[type="text"], input[type="search"], ' +
  'input[type="url"], input[type="email"], input[type="tel"], textarea';

function resolveDictationField(target) {
  if (!(target instanceof Element)) return null;
  const field = target.closest(`${_DICTATION_INPUT_SELECTOR}, [contenteditable="true"]`);
  if (!field) return null;
  if (field.matches('input, textarea') && (field.disabled || field.readOnly)) return null;
  return field;
}

function resolveDictationTarget(target) {
  if (target instanceof Element && target.closest('.term-xterm')) return 'term';
  if (target instanceof Element && target.closest('.CodeMirror')) return 'code';
  const field = resolveDictationField(target);
  if (field) return { kind: 'field', el: field };
  const codePanel = document.getElementById('code-panel');
  if (codePanel && !codePanel.hidden) return 'code';
  if (window.sntnlTerminalDock?.isOpen?.()) return 'term';
  return null;
}

function insertIntoEditable(el, text) {
  if (!(el instanceof Element) || !document.contains(el)) return false;
  if (el.matches('input, textarea')) {
    if (el.disabled || el.readOnly) return false;
    el.focus();
    const start = el.selectionStart ?? el.value.length;
    const end = el.selectionEnd ?? el.value.length;
    el.setRangeText(text, start, end, 'end');
    // Frameworks and listeners key off input events, not value writes.
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }
  const host = el.closest('[contenteditable="true"]');
  if (host) {
    host.focus();
    // execCommand preserves the caret and native undo; append is the fallback.
    if (document.execCommand('insertText', false, text)) return true;
    host.append(document.createTextNode(text));
    host.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }
  return false;
}

function deliverDictation(target, transcript) {
  let delivered = false;
  let label = '⌁ INSERTED';
  if (target && target.kind === 'field') {
    delivered = insertIntoEditable(target.el, transcript);
  } else if (target === 'code') {
    delivered = Boolean(window.sntnlCode?.insertDictation?.(transcript));
    label = '⌁ INSERTED · CODE';
  } else {
    delivered = Boolean(window.sntnlTerminalDock?.paste?.(transcript));
    label = '⌁ INSERTED · TERM';
  }
  if (delivered) {
    setVoiceStatus(label);
    flashCoreExecuting();
  } else {
    setVoiceStatus('TARGET UNAVAILABLE');
    showResult(transcript, null);
  }
  resetSoon();
}

function onKeyDown(event) {
  if (event.ctrlKey && isConfiguredVoiceHotkey(event) && !event.repeat) {
    if (!state.available) {
      setVoiceStatus('OFFLINE');
      return;
    }
    event.preventDefault();
    state.captureTarget = resolveDictationTarget(event.target);
    state.spaceHeld = true;
    state.spacePressedAt = performance.now();
    state.pendingTapMode = false;
    startRecording();
    return;
  }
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
  if (!isConfiguredVoiceHotkey(event) || event.repeat) return;
  if (keyTargetIsTypable(event.target)) return;
  if (voicePrefs.toggle) {
    if (!state.available) {
      setVoiceStatus('OFFLINE');
      return;
    }
    event.preventDefault();
    state.spacePressedAt = performance.now();
    if (state.recorder) {
      state.spaceHeld = false;
      stopRecording(false);
      return;
    }
    state.captureTarget = null;
    state.spaceHeld = true;
    state.pendingTapMode = true;
    startRecording();
    return;
  }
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
  state.captureTarget = null;
  state.spaceHeld = true;
  startRecording();
  state.spacePressedAt = performance.now();
  state.pendingTapMode = false;
}

function onKeyUp(event) {
  if (!isConfiguredVoiceHotkey(event)) return;
  if (voicePrefs.toggle) return;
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
    state.streamingAvailable = Boolean(stats.streaming);
    applyVoicePrefs({
      hotkey: stats.voice_hotkey,
      toggle: stats.voice_hotkey_toggle,
      deviceId: stats.voice_input_device
    });
  } catch (_) {
    state.available = false;
    state.streamingAvailable = false;
  }
  setVoiceStatus(state.available ? 'READY' : 'OFFLINE');
  setTag(state.available ? 'VOICE.READY' : 'VOICE.STANDBY');
}

initVoice();
