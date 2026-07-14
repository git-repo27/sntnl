// Audio I/O HUD adapter. The shared core owns mic capture, STT streaming,
// dictation, command/converse precedence, and preference handling; this file
// keeps HUD rendering, orb state, deck intent seams, and TTS playback.

import { pulse, setCoreState } from './core.js';
import { watchMicStream, stopMicWatch, watchAckAudio, getMicLevel } from './audioReactive.js';
import { executeVoiceCommand, matchVoiceCommand } from './voiceCommands.js';
import {
  createVoiceCore,
  formatVoiceHotkey,
  keyTargetIsTypable as sharedKeyTargetIsTypable,
  normalize,
  resolveDictationField
} from '../../shared/voiceCore.js';

const TTS_STATS_URL = '/api/tts/stats';
const TTS_SYNTH_URL = '/api/tts/synthesize';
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
  matchedButton: null,
  coreFlashTimer: null,
  ttsAvailable: false,
  ttsChecked: false
};

let voiceCore = null;

function updateVoiceHotkeyHint(prefs = {}) {
  if (!refs.hotkeyHint) return;
  const hotkeyLabel = formatVoiceHotkey(prefs.hotkey || 'Space');
  refs.hotkeyHint.textContent = prefs.toggle
    ? `${hotkeyLabel} TO TOGGLE`
    : `HOLD ${hotkeyLabel} TO TALK`;
}

export function applyVoicePrefs({ hotkey, toggle, deviceId } = {}) {
  voiceCore?.applyVoicePrefs({ hotkey, toggle, deviceId });
}

function setVoiceStatus(text) {
  if (refs.voiceStatus) refs.voiceStatus.textContent = text;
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
    // This HUD adapter only speaks through /api/tts/synthesize. Browser mode
    // belongs to clients that implement Web Speech and is not server-ready.
    state.ttsAvailable = stats.server_available === true;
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

function hideResult() {
  if (refs.result) refs.result.hidden = true;
  state.matchedButton = null;
}

function showStreamingPartial(partialText) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  const partial = String(partialText || '').trim();
  if (!partial) return;
  voiceCore?.clearResetTimer();
  refs.resultText.textContent = `“${partial}”`;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
}

function showResult(transcript, matchedButton) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  voiceCore?.clearResetTimer();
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
  if (!matchedButton) voiceCore?.resetSoon();
}

function showCommandResult(command, capture = null) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  voiceCore?.clearResetTimer();
  const suffix = capture ? ` · ${capture}` : '';
  refs.resultText.textContent = `⌁ ${command.label}${suffix}`;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
  voiceCore?.resetSoon();
}

function showDictationResult() {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  voiceCore?.clearResetTimer();
  refs.resultText.textContent = '✎ CAPTURED';
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
  voiceCore?.resetSoon();
}

function showConverseReply(reply) {
  if (!refs.result || !refs.resultText || !refs.resultAction) return;
  voiceCore?.clearResetTimer();
  refs.resultText.textContent = reply;
  state.matchedButton = null;
  refs.resultAction.textContent = '';
  refs.resultAction.hidden = true;
  refs.resultAction.disabled = true;
  refs.result.hidden = false;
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
  voiceCore?.resetSoon();
  button.click();
}

// Feature 5 seam: voice actions land visibly on the core orb - same pulse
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

function setHudPhase(phase) {
  if (phase === 'listening') {
    setCoreState('listening');
    return;
  }
  if (phase === 'thinking') {
    setCoreState('thinking');
    return;
  }
  if (phase === 'idle' && !state.coreFlashTimer) {
    setCoreState('idle');
  }
}

function keyTargetIsTypable(target) {
  if (sharedKeyTargetIsTypable(target)) return true;
  // xterm owns its keystrokes when the terminal panel has focus
  if (target instanceof Element && target.closest('.term-xterm')) return true;
  // the CODE workspace owns all keys while open (editor, tree, commit box)
  const codePanel = document.getElementById('code-panel');
  if (codePanel && !codePanel.hidden) return true;
  return false;
}

// Dictate-into-surface: xterm and CodeMirror keep their dedicated seams before
// generic focused editables because raw insertion would corrupt internal state.
function resolveHudDictationTarget(target) {
  if (target instanceof Element && target.closest('.term-xterm')) return 'term';
  if (target instanceof Element && target.closest('.CodeMirror')) return 'code';
  const field = resolveDictationField(target);
  if (field) return { kind: 'field', el: field };
  const codePanel = document.getElementById('code-panel');
  if (codePanel && !codePanel.hidden) return 'code';
  if (window.sntnlTerminalDock?.isOpen?.()) return 'term';
  return null;
}

function onRecordingStart(stream) {
  watchMicStream(stream);
  setTag('VOICE.LIVE');
  setWaveLive(true);
}

function onRecordingStop() {
  stopMicWatch();
  setWaveLive(false);
  setTag(voiceCore?.state.available ? 'VOICE.READY' : 'VOICE.STANDBY');
}

function initVoice() {
  if (!refs.panel) return;
  if (refs.resultAction) {
    refs.resultAction.addEventListener('click', confirmMatched);
  }

  voiceCore = createVoiceCore({
    onStatus: setVoiceStatus,
    onPrefs: updateVoiceHotkeyHint,
    onPartial: showStreamingPartial,
    onResult: showResult,
    onCommandResult: showCommandResult,
    onDictationResult: showDictationResult,
    onDictationDelivered: flashCoreExecuting,
    onConverseReply: showConverseReply,
    onReset: hideResult,
    onHideResult: hideResult,
    onRecordingStart,
    onRecordingStop,
    onPhase: setHudPhase,
    onExecute: flashCoreExecuting,
    hasPendingResult: () => Boolean(state.matchedButton && !refs.result?.hidden),
    hasVisibleResult: () => Boolean(refs.result && !refs.result.hidden),
    confirmResult: confirmMatched,
    clearResult: hideResult,
    matchCommand: matchVoiceCommand,
    runCommand: executeVoiceCommand,
    matchIntent,
    speak: speakAck,
    ackPhraseForCommand,
    getMicLevel,
    keyTargetIsTypable,
    resolveDictationTarget: resolveHudDictationTarget,
    insertCode: (transcript) => window.sntnlCode?.insertDictation?.(transcript),
    pasteTerm: (transcript) => window.sntnlTerminalDock?.paste?.(transcript)
  });
  window.sntnlVoice = voiceCore;
  voiceCore.init().then(() => {
    setTag(voiceCore.state.available ? 'VOICE.READY' : 'VOICE.STANDBY');
  });
}

initVoice();
