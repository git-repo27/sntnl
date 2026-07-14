// Shared voice capture core for HUD and classic surfaces.
// Owns recorder lifecycle, streaming STT fallback, dictation insertion,
// command/converse routing, and voice preference application. Rendering,
// command tables, orb effects, and TTS playback stay adapter-owned hooks.

const STATS_URL = '/api/stt/stats';
const TRANSCRIBE_URL = '/api/stt/transcribe';
const VAD_PROBE_URL = '/api/stt/vad-probe';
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
// deliver the 101 back - the socket then sits in CONNECTING forever while
// frames queue into it. Give up early so the POST fallback fires fast.
const STREAM_CONNECT_TIMEOUT_MS = 1500;
const TAP_SILENT_PROBES_TO_STOP = 3;
const TAP_FALLBACK_MAX_MS = 8000;
const DEFAULT_VOICE_HOTKEY = 'Space';

const _DICTATION_INPUT_SELECTOR =
  'input:not([type]), input[type="text"], input[type="search"], ' +
  'input[type="url"], input[type="email"], input[type="tel"], textarea';

function noop() {}

export function normalize(text) {
  return String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9 ]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function formatVoiceHotkey(code) {
  if (code === 'Space') return 'SPACE';
  if (code.startsWith('Key') && code.length === 4) return code.slice(3).toUpperCase();
  if (code.startsWith('Digit') && code.length === 6) return code.slice(5);
  return code.replace(/([a-z])([A-Z])/g, '$1 $2').toUpperCase();
}

export function applyVoicePrefsToCore(voicePrefs, { hotkey, toggle, deviceId } = {}, onChange = noop) {
  const normalizedHotkey = String(hotkey || '').trim();
  voicePrefs.hotkey = normalizedHotkey || DEFAULT_VOICE_HOTKEY;
  voicePrefs.toggle = Boolean(toggle);
  voicePrefs.deviceId = String(deviceId || '');
  onChange({ ...voicePrefs });
  return voicePrefs;
}

export function keyTargetIsTypable(target) {
  if (!(target instanceof Element)) return false;
  return Boolean(target.closest('input, textarea, select, [contenteditable="true"]'));
}

export function resolveDictationField(target) {
  if (!(target instanceof Element)) return null;
  const field = target.closest(`${_DICTATION_INPUT_SELECTOR}, [contenteditable="true"]`);
  if (!field) return null;
  if (field.matches('input, textarea') && (field.disabled || field.readOnly)) return null;
  return field;
}

export function resolveDictationTarget(target) {
  const field = resolveDictationField(target);
  if (field) return { kind: 'field', el: field };
  return null;
}

export function insertIntoEditable(el, text) {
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

export function deliverDictation(target, transcript, hooks = {}) {
  let delivered = false;
  let label = '⌁ INSERTED';
  if (target && target.kind === 'field') {
    delivered = insertIntoEditable(target.el, transcript);
  } else if (target && target.kind === 'custom' && typeof target.insert === 'function') {
    delivered = Boolean(target.insert(transcript));
    label = target.label || label;
  } else if (target === 'code') {
    delivered = Boolean(hooks.insertCode?.(transcript));
    label = '⌁ INSERTED · CODE';
  } else {
    delivered = Boolean(hooks.pasteTerm?.(transcript));
    label = '⌁ INSERTED · TERM';
  }
  if (delivered) {
    hooks.onStatus?.(label);
    hooks.onDelivered?.(target, transcript);
  } else {
    hooks.onStatus?.('TARGET UNAVAILABLE');
    hooks.onResult?.(transcript, null);
  }
  hooks.onResetSoon?.();
  return delivered;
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

function defaultAckPhraseForCommand(command) {
  return normalize(command?.label || '');
}

function defaultRunCommand(match) {
  if (!match?.command?.run) return null;
  return match.command.run(match.capture);
}

function defaultOptions(options) {
  return {
    onStatus: noop,
    onPrefs: noop,
    onPartial: noop,
    onResult: noop,
    onCommandResult: noop,
    onDictationResult: noop,
    onDictationDelivered: noop,
    onConverseReply: noop,
    onReset: noop,
    onHideResult: noop,
    onRecordingStart: noop,
    onRecordingStop: noop,
    onPhase: noop,
    onExecute: noop,
    hasPendingResult: () => false,
    hasVisibleResult: () => false,
    confirmResult: noop,
    clearResult: noop,
    matchCommand: () => null,
    runCommand: defaultRunCommand,
    matchIntent: () => null,
    speak: noop,
    ackPhraseForCommand: defaultAckPhraseForCommand,
    getMicLevel: () => null,
    keyTargetIsTypable,
    resolveDictationTarget,
    requireDictationTarget: false,
    insertCode: null,
    pasteTerm: null,
    windowObject: window,
    documentObject: document,
    ...options
  };
}

export function createVoiceCore(userOptions = {}) {
  const options = defaultOptions(userOptions);
  const win = options.windowObject;
  const doc = options.documentObject;
  const state = {
    initialized: false,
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
    captureTarget: null
  };

  const voicePrefs = {
    hotkey: DEFAULT_VOICE_HOTKEY,
    toggle: false,
    deviceId: ''
  };

  function setStatus(text) {
    options.onStatus(text);
  }

  function setVoiceStatus(text) {
    setStatus(text);
  }

  function setStatusWithLatency(status, latencyMs, engine) {
    const engineLabel = engine ? ` · ${engine}` : '';
    setStatus(`${status} · ${(latencyMs / 1000).toFixed(1)}s${engineLabel}`);
  }

  function clearResetTimer() {
    if (state.resetTimer) {
      win.clearTimeout(state.resetTimer);
      state.resetTimer = 0;
    }
  }

  function resetSoon(delayMs = RESULT_RESET_MS) {
    clearResetTimer();
    state.resetTimer = win.setTimeout(() => {
      options.onReset();
      setStatus(state.available ? 'READY' : 'OFFLINE');
    }, delayMs);
  }

  function clearTapTimers() {
    if (state.tapChunkTimer) {
      win.clearInterval(state.tapChunkTimer);
      state.tapChunkTimer = 0;
    }
    if (state.tapFallbackStopTimer) {
      win.clearTimeout(state.tapFallbackStopTimer);
      state.tapFallbackStopTimer = 0;
    }
    if (state.tapFallbackCountdownTimer) {
      win.clearInterval(state.tapFallbackCountdownTimer);
      state.tapFallbackCountdownTimer = 0;
    }
  }

  function clearHoldChunkTimer() {
    if (state.holdChunkTimer) {
      win.clearInterval(state.holdChunkTimer);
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
      win.clearInterval(state.tapChunkTimer);
      state.tapChunkTimer = 0;
    }
    state.tapFallback = true;
    state.tapFallbackStartedAt = performance.now();
    updateTapFallbackCountdown();
    state.tapFallbackCountdownTimer = win.setInterval(updateTapFallbackCountdown, 250);
    state.tapFallbackStopTimer = win.setTimeout(() => {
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
    state.tapChunkTimer = win.setInterval(requestTapChunk, VAD_CHUNK_MS);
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
    // Prefer the adapter's local analyser when available: zero server calls and
    // it decodes nothing. The server probe can choke on headerless continuation
    // chunks and degrade to AUTO 8S.
    const level = options.getMicLevel();
    if (level !== null && level !== undefined) {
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

  function clearStreamConnectTimer() {
    if (state.streamConnectTimer) {
      win.clearTimeout(state.streamConnectTimer);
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
      win.sntnlVoiceStream = state.streamDebug;
      state.streamConnectTimer = window.setTimeout(() => {
        state.streamConnectTimer = 0;
        if (state.streamSocket === socket && socket.readyState === WebSocket.CONNECTING) {
          markStreamFailed(`socket still CONNECTING after ${STREAM_CONNECT_TIMEOUT_MS}ms - proxy/tunnel likely swallowing the upgrade`);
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
          options.onPartial(payload.text);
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
    options.onRecordingStop();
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
    options.onHideResult();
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
      state.stream = await getVoiceMediaStream();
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
    options.onRecordingStart(state.stream);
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
    options.onPhase('listening');
    if (state.pendingTapMode) {
      activateTapMode();
    } else {
      setVoiceStatus('LISTENING');
      if (state.streamFinalPromise) {
        requestTapChunk();
        state.holdChunkTimer = win.setInterval(requestTapChunk, VAD_CHUNK_MS);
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

  function handleCommandRunResult(commandResult, voiceCommand) {
    Promise.resolve(commandResult)
      .then((result) => {
        if (result?.ok === false && result.label) {
          setStatus(result.label);
          options.onCommandResult({ label: result.label }, null);
        }
        if (result?.ack) {
          options.speak(result.ack);
        } else if (!voiceCommand.capture) {
          // Some UI-only commands are asynchronous but have no structured
          // result. Preserve their ordinary ack, after completion, while
          // endpoint-backed commands supply an explicit success/failure ack.
          options.speak(options.ackPhraseForCommand(voiceCommand.command));
        }
      })
      .catch(() => {
        setStatus('COMMAND FAILED');
        options.onCommandResult({ label: 'COMMAND FAILED' }, null);
        options.speak('command failed');
      });
  }

  async function handleTranscriptionPayload(payload, transcribeStartedAt, latencyMs) {
    const transcript = String(payload.text || '').trim();
    if (!transcript) {
      state.captureTarget = null;
      setStatus('NOTHING HEARD');
      resetSoon();
      return;
    }
    // Dictate-into-surface takes the RAW transcript - no command matching.
    if (state.captureTarget) {
      const target = state.captureTarget;
      state.captureTarget = null;
      deliverDictation(target, transcript, {
        insertCode: options.insertCode,
        pasteTerm: options.pasteTerm,
        onStatus: setStatus,
        onDelivered: options.onDictationDelivered,
        onResult: options.onResult,
        onResetSoon: resetSoon
      });
      return;
    }
    const dictatedNote = parseDictatedNote(transcript);
    if (dictatedNote) {
      const captured = await captureDictatedNote(dictatedNote);
      if (captured) {
        setStatusWithLatency('CAPTURED', performance.now() - transcribeStartedAt, payload.engine);
        options.onExecute();
        options.onDictationResult();
        options.speak('captured');
      } else {
        setStatus('CAPTURE FAILED');
        resetSoon();
      }
      return;
    }
    const voiceCommand = options.matchCommand(transcript);
    if (voiceCommand && voiceCommand.command.say) {
      // Hardcoded reply: no LLM, no THINKING state - speak as soon as the
      // transcript matches. TTS output is cached adapter-side/server-side, so
      // repeats start near-instantly.
      setStatusWithLatency('COMMAND', latencyMs, payload.engine);
      options.onExecute();
      options.onConverseReply(voiceCommand.command.say);
      options.speak(voiceCommand.command.say);
      resetSoon(CONVERSE_RESET_MS);
      return;
    }
    if (voiceCommand) {
      const commandResult = options.runCommand(voiceCommand);
      setStatusWithLatency('COMMAND', latencyMs, payload.engine);
      options.onExecute();
      options.onCommandResult(voiceCommand.command, voiceCommand.capture);
      const returnsResult = commandResult !== null && commandResult !== undefined;
      if (voiceCommand.capture || returnsResult) {
        // Endpoint-backed runners return a Promise<{ok, ack}>. Do not speak a
        // success-style default acknowledgement until that result says the
        // response succeeded; failures use the same structured ack pathway.
        handleCommandRunResult(commandResult, voiceCommand);
      } else {
        options.speak(options.ackPhraseForCommand(voiceCommand.command));
      }
      return;
    }
    setStatusWithLatency('HEARD', latencyMs, payload.engine);
    const intentMatch = options.matchIntent(transcript);
    if (intentMatch) {
      options.onResult(transcript, intentMatch);
      return;
    }
    // No command, no dictation, no intent: talk to him. Unmatched speech goes
    // to the LOCAL model (operator 2026-07-07) and the reply is spoken.
    options.onResult(transcript, null);
    converse(transcript);
  }

  async function converse(text) {
    options.onPhase('thinking');
    setStatus('THINKING');
    try {
      const response = await fetch(CONVERSE_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text })
      });
      if (!response.ok) {
        setStatus(response.status === 503 ? 'NO LOCAL MODEL' : 'BRAIN ERROR');
        resetSoon();
        return;
      }
      const payload = await response.json();
      const reply = String(payload.text || '').trim();
      if (!reply) {
        setStatus('NO REPLY');
        resetSoon();
        return;
      }
      options.onExecute();
      options.onConverseReply(reply);
      options.speak(reply);
      setStatus('SPOKE');
      resetSoon(CONVERSE_RESET_MS);
    } catch (_) {
      setStatus('BRAIN ERROR');
      resetSoon();
    } finally {
      options.onPhase('idle');
    }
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

    if (state.cancelled || durationMs < MIN_CAPTURE_MS || blob.size === 0) {
      options.onPhase('idle');
      resetStreamSession();
      setStatus(state.available ? 'READY' : 'OFFLINE');
      return;
    }

    const streamFinalPromise = sendStreamEnd();
    state.busy = true;
    setStatus('TRANSCRIBING');
    // Straight listening->thinking: an idle blip here made the HUD orb start
    // its slow exhale and snap back in on every release.
    options.onPhase('thinking');
    try {
      const transcribeStartedAt = performance.now();
      if (streamFinalPromise) {
        // Watchdog: a black-holed tunnel emits neither final nor close - never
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
        setStatus(response.status === 503 ? 'OFFLINE' : 'STT ERROR');
        resetSoon();
        return;
      }
      const payload = await response.json();
      await handleTranscriptionPayload(payload, transcribeStartedAt, latencyMs);
    } catch (_) {
      setStatus('STT ERROR');
      resetSoon();
    } finally {
      resetStreamSession();
      state.busy = false;
      options.onPhase('idle');
    }
  }

  function isConfiguredVoiceHotkey(event) {
    return event.code === voicePrefs.hotkey;
  }

  function startDictationFromEvent(event) {
    const target = options.resolveDictationTarget(event.target);
    if (!target && options.requireDictationTarget) {
      setStatus('NO TARGET');
      resetSoon();
      return;
    }
    state.captureTarget = target;
    state.spaceHeld = true;
    state.spacePressedAt = performance.now();
    state.pendingTapMode = false;
    startRecording();
  }

  function onKeyDown(event) {
    if (event.ctrlKey && isConfiguredVoiceHotkey(event) && !event.repeat) {
      if (!state.available) {
        setStatus('OFFLINE');
        return;
      }
      event.preventDefault();
      startDictationFromEvent(event);
      return;
    }
    if (
      event.code === 'Enter' && options.hasPendingResult()
      && !options.keyTargetIsTypable(event.target)
    ) {
      event.preventDefault();
      options.confirmResult();
      return;
    }
    if (event.code === 'Escape') {
      if (state.recorder) {
        stopRecording(true);
        setStatus('CANCELLED');
        resetSoon();
      } else if (options.hasVisibleResult()) {
        options.clearResult();
        setStatus(state.available ? 'READY' : 'OFFLINE');
      }
      return;
    }
    if (!isConfiguredVoiceHotkey(event) || event.repeat) return;
    if (options.keyTargetIsTypable(event.target)) return;
    if (voicePrefs.toggle) {
      if (!state.available) {
        setStatus('OFFLINE');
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
      setStatus('OFFLINE');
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

  function applyVoicePrefs(prefs = {}) {
    applyVoicePrefsToCore(voicePrefs, prefs, options.onPrefs);
  }

  async function init() {
    if (state.initialized) return;
    state.initialized = true;
    doc.addEventListener('keydown', onKeyDown);
    doc.addEventListener('keyup', onKeyUp);
    win.addEventListener('beforeunload', stopTracks);

    try {
      const response = await fetch(STATS_URL, { credentials: 'same-origin' });
      const stats = response.ok ? await response.json() : {};
      // This core posts audio to server-only endpoints. Browser Web Speech is
      // implemented by other surfaces, so browser_mode must remain NOT READY
      // here rather than being mistaken for server availability.
      state.available = stats.server_available === true && stats.browser_mode !== true;
      state.streamingAvailable = state.available && Boolean(stats.streaming);
      applyVoicePrefs({
        hotkey: stats.voice_hotkey,
        toggle: stats.voice_hotkey_toggle,
        deviceId: stats.voice_input_device
      });
    } catch (_) {
      state.available = false;
      state.streamingAvailable = false;
    }
    setStatus(state.available ? 'READY' : 'NOT READY');
  }

  function destroy() {
    doc.removeEventListener('keydown', onKeyDown);
    doc.removeEventListener('keyup', onKeyUp);
    win.removeEventListener('beforeunload', stopTracks);
    clearResetTimer();
    clearTapTimers();
    clearHoldChunkTimer();
    resetStreamSession();
    stopTracks();
    state.initialized = false;
  }

  return {
    state,
    voicePrefs,
    init,
    destroy,
    applyVoicePrefs,
    startRecording,
    stopRecording,
    cancel: () => stopRecording(true),
    resetSoon,
    clearResetTimer
  };
}
