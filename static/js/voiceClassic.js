import {
  createVoiceCore,
  formatVoiceHotkey,
  keyTargetIsTypable,
  normalize,
  resolveDictationField
} from '../shared/voiceCore.js';
import { openMarket, runBriefing } from './market.js';
import cookbookModule from './cookbook.js';
import './tts-ai.js';

const BRAIN_SEARCH_URL = '/api/sntnl/brain/search';
const RESEARCH_URL = '/api/research/start';

const SELF_INTRO =
  "I'm Sentinel — guardian, secretary, and the only member of staff who " +
  "lives inside the graphics card. Everything I hear, think, and say stays " +
  "in this room. Tea, regrettably, remains beyond my capabilities.";

const refs = {
  pill: document.getElementById('classic-voice-pill'),
  status: document.getElementById('classic-voice-status'),
  mic: document.getElementById('classic-voice-mic'),
  hint: document.getElementById('classic-voice-hotkey'),
  toast: document.getElementById('classic-voice-toast'),
  transcript: document.getElementById('classic-voice-transcript'),
  reply: document.getElementById('classic-voice-reply')
};

let voiceCore = null;
let toastTimer = 0;

function openMarketCommand() {
  openMarket();
}

async function runMarketBriefCommand() {
  openMarket();
  const result = await runBriefing();
  if (result?.ok) {
    return { ok: true, label: 'MARKET BRIEF', ack: 'market brief started' };
  }
  if (result?.reason === 'already-running') {
    return { ok: false, label: 'BRIEF RUNNING', ack: 'brief already running' };
  }
  return { ok: false, label: 'BRIEF FAILED', ack: 'brief failed' };
}

async function openCookbookCommand() {
  await cookbookModule.open();
}

function openFeaturesCommand() {
  const modal = document.getElementById('features-modal');
  if (!modal || modal.classList.contains('hidden')) {
    document.getElementById('rail-features')?.click();
  }
}

async function runBrainVoiceSearch(capture) {
  const query = String(capture || '').trim();
  if (!query) return { ok: false, label: 'SEARCH EMPTY', ack: 'search empty' };
  try {
    const response = await fetch(`${BRAIN_SEARCH_URL}?q=${encodeURIComponent(query)}`, {
      credentials: 'same-origin'
    });
    if (response.ok) return { ok: true, label: 'SEARCH BRAIN', ack: 'searching' };
  } catch (_) {}
  return { ok: false, label: 'SEARCH FAILED', ack: 'search failed' };
}

async function runDeepResearch(topic) {
  const query = String(topic || '').trim();
  try {
    const response = await fetch(RESEARCH_URL, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query })
    });
    if (response.ok) {
      return { ok: true, label: 'DEEP RESEARCH', ack: 'research started' };
    }
  } catch (_) {}
  return { ok: false, label: 'NO MODEL CONNECTED', ack: 'no model connected' };
}

export const COMMANDS = [
  { phrase: 'open market', label: 'OPEN MARKET', run: openMarketCommand },
  { phrase: 'market brief', label: 'MARKET BRIEF', run: runMarketBriefCommand },
  { phrase: 'open cookbook', label: 'OPEN COOKBOOK', run: openCookbookCommand },
  { phrase: 'open features', label: 'OPEN FEATURES', run: openFeaturesCommand },
  { phrase: 'tell me about yourself', label: 'INTRODUCTION', say: SELF_INTRO },
  { phrase: 'introduce yourself', label: 'INTRODUCTION', say: SELF_INTRO }
];

export const PREFIX_COMMANDS = [
  { prefix: 'search brain', label: 'SEARCH BRAIN', run: runBrainVoiceSearch },
  { prefix: 'deep research', label: 'DEEP RESEARCH', run: runDeepResearch }
];

export function matchClassicVoiceCommand(transcript) {
  const spoken = normalize(transcript);
  if (!spoken) return null;
  let best = null;
  for (const command of COMMANDS) {
    const words = command.phrase.split(' ');
    if (!words.every((word) => spoken.includes(word))) continue;
    if (!best || command.phrase.length > best.phrase.length) {
      best = command;
    }
  }
  if (best) return { command: best, capture: null };
  for (const command of [...PREFIX_COMMANDS].sort((a, b) => b.prefix.length - a.prefix.length)) {
    if (spoken.startsWith(command.prefix + ' ')) {
      const capture = spoken.slice(command.prefix.length + 1).trim();
      if (capture) return { command, capture };
    }
  }
  return null;
}

export function executeClassicVoiceCommand(match) {
  if (!match?.command?.run) return null;
  return match.command.run(match.capture);
}

function ackPhraseForCommand(command) {
  return normalize(command?.label || '');
}

function clearToastTimer() {
  if (toastTimer) {
    window.clearTimeout(toastTimer);
    toastTimer = 0;
  }
}

function hideToast() {
  clearToastTimer();
  if (refs.toast) refs.toast.hidden = true;
}

function scheduleToastFade() {
  clearToastTimer();
  toastTimer = window.setTimeout(hideToast, 7000);
}

function showToast(transcript = '', reply = '') {
  if (!refs.toast || !refs.transcript || !refs.reply) return;
  clearToastTimer();
  refs.transcript.textContent = transcript ? `“${transcript}”` : '';
  refs.reply.textContent = reply;
  refs.toast.hidden = false;
  scheduleToastFade();
}

function statusState(text) {
  const value = String(text || '').toUpperCase();
  if (value.startsWith('LISTENING')) return 'listening';
  if (value.startsWith('THINKING') || value.startsWith('TRANSCRIBING')) return 'thinking';
  if (value.startsWith('SPOKE') || value.startsWith('COMMAND') || value.startsWith('CAPTURED')) return 'spoke';
  if (
    value.includes('ERROR') || value.includes('DENIED') || value.includes('OFFLINE')
    || value.includes('FAILED') || value.includes('NO MIC') || value.includes('NO TARGET')
  ) return 'error';
  return 'ready';
}

function setClassicStatus(text) {
  const status = String(text || '');
  if (refs.status) refs.status.textContent = status;
  if (refs.pill) refs.pill.dataset.state = statusState(status);
}

function setClassicPhase(phase) {
  if (!refs.pill) return;
  refs.pill.dataset.phase = phase;
}

function setClassicPrefs(prefs = {}) {
  const label = formatVoiceHotkey(prefs.hotkey || 'Space');
  const holdSpaceLabel = prefs.toggle ? `${label} toggles` : `Hold ${label}`;
  const dictateSpaceLabel = 'Ctrl+Space';
  if (refs.hint) refs.hint.textContent = `${holdSpaceLabel} · ${dictateSpaceLabel}`;
}

function showPartial(partialText) {
  const partial = String(partialText || '').trim();
  if (!partial) return;
  showToast(partial, '');
}

function showResult(transcript) {
  showToast(transcript, '');
}

function showCommandResult(command, capture = null) {
  const suffix = capture ? ` · ${capture}` : '';
  showToast('', `⌁ ${command.label}${suffix}`);
}

function showDictationResult() {
  showToast('', '✎ CAPTURED');
}

function showConverseReply(reply) {
  if (!refs.toast || !refs.reply) return;
  clearToastTimer();
  refs.reply.textContent = reply;
  refs.toast.hidden = false;
  scheduleToastFade();
}

function onRecordingStart() {
  refs.pill?.classList.add('is-live');
  refs.mic?.setAttribute('aria-hidden', 'true');
}

function onRecordingStop() {
  refs.pill?.classList.remove('is-live');
}

function isPasswordField(target) {
  return target instanceof Element && Boolean(target.closest('input[type="password"]'));
}

function resolveClassicDictationTarget(target) {
  if (isPasswordField(target) || isPasswordField(document.activeElement)) return null;
  const directField = resolveDictationField(target);
  if (directField) return { kind: 'field', el: directField };
  const activeField = resolveDictationField(document.activeElement);
  if (activeField) return { kind: 'field', el: activeField };
  const composer = document.getElementById('message');
  if (composer && !composer.disabled && !composer.readOnly) return { kind: 'field', el: composer };
  return null;
}

async function speakClassic(text) {
  const phrase = String(text || '').trim();
  if (!phrase) return;
  try {
    await window.aiTTSManager?.play?.(phrase);
  } catch (_) {}
}

function applyPrefsFromSettingsControls() {
  if (!voiceCore) return;
  const hotkeyButton = document.getElementById('voice-hotkey');
  const toggleInput = document.getElementById('voice-hotkey-toggle');
  const deviceSelect = document.getElementById('voice-input-device');
  voiceCore.applyVoicePrefs({
    hotkey: hotkeyButton?.dataset.voiceHotkeyCode || undefined,
    toggle: Boolean(toggleInput?.checked),
    deviceId: deviceSelect?.value || ''
  });
}

function wireClassicSettingsSync() {
  const hotkeyButton = document.getElementById('voice-hotkey');
  const toggleInput = document.getElementById('voice-hotkey-toggle');
  const deviceSelect = document.getElementById('voice-input-device');
  const deferApply = () => window.setTimeout(applyPrefsFromSettingsControls, 0);
  toggleInput?.addEventListener('change', deferApply);
  deviceSelect?.addEventListener('change', deferApply);
  hotkeyButton?.addEventListener('click', deferApply);
  if (hotkeyButton && typeof MutationObserver !== 'undefined') {
    new MutationObserver(deferApply).observe(hotkeyButton, {
      attributes: true,
      childList: true,
      subtree: true
    });
  }
}

function initClassicVoice() {
  if (!refs.pill) return;
  voiceCore = createVoiceCore({
    onStatus: setClassicStatus,
    onPrefs: setClassicPrefs,
    onPartial: showPartial,
    onResult: showResult,
    onCommandResult: showCommandResult,
    onDictationResult: showDictationResult,
    onDictationDelivered: () => showToast('', '⌁ INSERTED'),
    onConverseReply: showConverseReply,
    onReset: hideToast,
    onHideResult: hideToast,
    onRecordingStart,
    onRecordingStop,
    onPhase: setClassicPhase,
    onExecute: () => {},
    hasVisibleResult: () => Boolean(refs.toast && !refs.toast.hidden),
    clearResult: hideToast,
    matchCommand: matchClassicVoiceCommand,
    runCommand: executeClassicVoiceCommand,
    speak: speakClassic,
    ackPhraseForCommand,
    keyTargetIsTypable,
    resolveDictationTarget: resolveClassicDictationTarget,
    requireDictationTarget: true
  });
  window.sntnlClassicVoice = {
    core: voiceCore,
    applyVoicePrefs: voiceCore.applyVoicePrefs,
    hideToast
  };
  refs.pill.addEventListener('click', () => {
    refs.pill.blur();
  });
  wireClassicSettingsSync();
  voiceCore.init();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initClassicVoice);
else initClassicVoice();
