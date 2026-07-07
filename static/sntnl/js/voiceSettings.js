import { applyVoicePrefs } from './voice.js';

const STATS_URL = '/api/stt/stats';
const SETTINGS_URL = '/api/auth/settings';
const TRANSCRIBE_URL = '/api/stt/transcribe';
const DEFAULT_HOTKEY = 'Space';
const MIC_TEST_MS = 3000;

const state = {
  dialog: null,
  deviceSelect: null,
  hotkeyButton: null,
  toggleInput: null,
  testButton: null,
  saveButton: null,
  statusText: null,
  resultText: null,
  levelFill: null,
  hotkey: DEFAULT_HOTKEY,
  toggle: false,
  deviceId: '',
  deviceLabel: '',
  original: {
    hotkey: DEFAULT_HOTKEY,
    toggle: false,
    deviceId: '',
    deviceLabel: ''
  },
  capturing: false,
  testing: false
};

function append(parent, child) {
  parent.appendChild(child);
  return child;
}

function element(tag, options = {}) {
  const node = document.createElement(tag);
  if (options.id) node.id = options.id;
  if (options.className) node.className = options.className;
  if (options.type) node.type = options.type;
  if (options.text) node.textContent = options.text;
  if (options.forId) node.setAttribute('for', options.forId);
  if (options.ariaLabel) node.setAttribute('aria-label', options.ariaLabel);
  return node;
}

function applyPanelStyle(node) {
  Object.assign(node.style, {
    position: 'fixed',
    right: '18px',
    top: '76px',
    zIndex: '70',
    width: 'min(360px, calc(100vw - 32px))',
    maxHeight: 'calc(100vh - 104px)',
    overflow: 'auto',
    padding: '14px',
    border: '1px solid var(--border-strong)',
    borderRadius: 'var(--panel-radius)',
    color: 'var(--text)',
    background: 'var(--panel-strong)',
    boxShadow: '0 18px 44px var(--shadow)'
  });
}

function applyStackStyle(node, gap = '10px') {
  Object.assign(node.style, {
    display: 'grid',
    gap
  });
}

function applyLabelStyle(node) {
  Object.assign(node.style, {
    display: 'grid',
    gap: '5px',
    color: 'var(--text-dim)',
    fontSize: '10px',
    textTransform: 'uppercase'
  });
}

function applyControlStyle(node) {
  Object.assign(node.style, {
    minHeight: '28px',
    border: '1px solid var(--border)',
    borderRadius: '3px',
    color: 'var(--text-hi)',
    background: 'var(--shade-strong)',
    font: 'inherit',
    fontSize: '12px'
  });
}

function createLabeledControl(labelText, control) {
  const label = element('label', { text: labelText, forId: control.id });
  applyLabelStyle(label);
  append(label, control);
  return label;
}

function buildDialog() {
  if (state.dialog) return;

  const dialog = element('section', { id: 'voice-settings-dialog' });
  dialog.hidden = true;
  dialog.setAttribute('role', 'dialog');
  dialog.setAttribute('aria-modal', 'false');
  dialog.setAttribute('aria-labelledby', 'voice-settings-title');
  applyPanelStyle(dialog);
  applyStackStyle(dialog, '12px');

  const header = element('header');
  Object.assign(header.style, {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px'
  });
  const title = element('h2', { id: 'voice-settings-title', text: 'VOICE SETTINGS' });
  Object.assign(title.style, {
    margin: '0',
    color: 'var(--text-hi)',
    fontSize: '13px',
    letterSpacing: '0.08em'
  });
  const closeButton = element('button', { className: 'hud-mini-button', type: 'button', text: 'CLOSE' });
  closeButton.addEventListener('click', close);
  append(header, title);
  append(header, closeButton);
  append(dialog, header);

  state.statusText = element('p', { text: '' });
  Object.assign(state.statusText.style, {
    margin: '0',
    minHeight: '18px',
    color: 'var(--text-dim)',
    fontSize: '11px'
  });
  state.statusText.setAttribute('aria-live', 'polite');
  append(dialog, state.statusText);

  state.deviceSelect = element('select', { id: 'voice-settings-device' });
  applyControlStyle(state.deviceSelect);
  state.deviceSelect.addEventListener('change', () => {
    state.deviceId = state.deviceSelect.value;
    state.deviceLabel = selectedDeviceLabel();
  });
  append(dialog, createLabeledControl('INPUT DEVICE', state.deviceSelect));

  state.hotkeyButton = element('button', {
    id: 'voice-settings-hotkey',
    className: 'hud-mini-button',
    type: 'button',
    text: friendlyHotkey(DEFAULT_HOTKEY)
  });
  state.hotkeyButton.addEventListener('click', startHotkeyCapture);
  append(dialog, createLabeledControl('HOTKEY', state.hotkeyButton));

  const toggleLabel = element('label', { forId: 'voice-settings-toggle' });
  Object.assign(toggleLabel.style, {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    color: 'var(--text)',
    fontSize: '11px',
    textTransform: 'uppercase'
  });
  state.toggleInput = element('input', { id: 'voice-settings-toggle', type: 'checkbox' });
  state.toggleInput.addEventListener('change', () => {
    state.toggle = state.toggleInput.checked;
  });
  append(toggleLabel, state.toggleInput);
  append(toggleLabel, document.createTextNode('HOTKEY TOGGLES LISTENING'));
  append(dialog, toggleLabel);

  const testPanel = element('section');
  applyStackStyle(testPanel, '8px');
  state.testButton = element('button', {
    id: 'voice-settings-test',
    className: 'hud-mini-button',
    type: 'button',
    text: 'TEST MIC'
  });
  state.testButton.addEventListener('click', runMicTest);
  append(testPanel, state.testButton);

  const meter = element('div', { ariaLabel: 'Mic test input level' });
  Object.assign(meter.style, {
    height: '8px',
    border: '1px solid var(--border)',
    borderRadius: '999px',
    overflow: 'hidden',
    background: 'var(--shade-strong)'
  });
  state.levelFill = element('div', { id: 'voice-settings-level' });
  Object.assign(state.levelFill.style, {
    width: '0%',
    height: '100%',
    background: 'var(--accent)',
    transition: 'width 80ms linear'
  });
  append(meter, state.levelFill);
  append(testPanel, meter);

  state.resultText = element('p', { id: 'voice-settings-result', text: '' });
  Object.assign(state.resultText.style, {
    margin: '0',
    minHeight: '18px',
    color: 'var(--text)',
    fontSize: '11px',
    overflowWrap: 'anywhere'
  });
  state.resultText.setAttribute('aria-live', 'polite');
  append(testPanel, state.resultText);
  append(dialog, testPanel);

  const actions = element('div');
  Object.assign(actions.style, {
    display: 'flex',
    justifyContent: 'flex-end',
    gap: '8px'
  });
  state.saveButton = element('button', {
    className: 'hud-mini-button',
    type: 'button',
    text: 'SAVE'
  });
  state.saveButton.addEventListener('click', save);
  append(actions, state.saveButton);
  append(dialog, actions);

  document.body.appendChild(dialog);
  state.dialog = dialog;
}

function setStatus(text) {
  if (state.statusText) state.statusText.textContent = text;
}

function setResult(text) {
  if (state.resultText) state.resultText.textContent = text;
}

function friendlyHotkey(code) {
  const value = String(code || DEFAULT_HOTKEY);
  if (value === 'Space') return 'SPACE';
  if (value.startsWith('Key') && value.length === 4) return value.slice(3).toUpperCase();
  if (value.startsWith('Digit') && value.length === 6) return value.slice(5);
  return value.replace(/([a-z])([A-Z])/g, '$1 $2').toUpperCase();
}

function renderPrefs() {
  if (state.hotkeyButton) state.hotkeyButton.textContent = friendlyHotkey(state.hotkey);
  if (state.toggleInput) state.toggleInput.checked = state.toggle;
  if (state.deviceSelect) state.deviceSelect.value = state.deviceId;
}

function selectedDeviceLabel() {
  if (!state.deviceSelect || !state.deviceSelect.value) return '';
  return state.deviceSelect.selectedOptions[0]?.textContent || '';
}

function clearDeviceOptions() {
  while (state.deviceSelect?.firstChild) state.deviceSelect.firstChild.remove();
}

function addDeviceOption(value, label) {
  const option = element('option', { text: label });
  option.value = value;
  append(state.deviceSelect, option);
}

async function populateDevices() {
  clearDeviceOptions();
  addDeviceOption('', 'SYSTEM DEFAULT');

  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const inputs = devices.filter((device) => device.kind === 'audioinput');
    const labeledInputs = inputs.filter((device) => device.label);
    for (const device of labeledInputs) {
      addDeviceOption(device.deviceId, device.label.toUpperCase());
    }
  } catch (_) {}

  if (
    state.deviceId
    && !Array.from(state.deviceSelect.options).some((option) => option.value === state.deviceId)
  ) {
    addDeviceOption(state.deviceId, (state.deviceLabel || 'SAVED DEVICE').toUpperCase());
  }
  state.deviceSelect.value = state.deviceId;
  state.deviceLabel = selectedDeviceLabel();
}

async function loadStats() {
  try {
    const response = await fetch(STATS_URL, { credentials: 'same-origin' });
    const stats = response.ok ? await response.json() : {};
    state.hotkey = String(stats.voice_hotkey || DEFAULT_HOTKEY);
    state.toggle = Boolean(stats.voice_hotkey_toggle);
    state.deviceId = String(stats.voice_input_device || '');
    state.deviceLabel = String(stats.voice_input_device_label || '');
  } catch (_) {
    state.hotkey = DEFAULT_HOTKEY;
    state.toggle = false;
    state.deviceId = '';
    state.deviceLabel = '';
  }
  state.original = {
    hotkey: state.hotkey,
    toggle: state.toggle,
    deviceId: state.deviceId,
    deviceLabel: state.deviceLabel
  };
}

function startHotkeyCapture() {
  if (state.capturing) return;
  state.capturing = true;
  if (state.hotkeyButton) state.hotkeyButton.textContent = 'PRESS A KEY';
  window.addEventListener('keydown', onHotkeyCapture, true);
}

function stopHotkeyCapture() {
  state.capturing = false;
  window.removeEventListener('keydown', onHotkeyCapture, true);
  if (state.hotkeyButton) state.hotkeyButton.textContent = friendlyHotkey(state.hotkey);
}

function onHotkeyCapture(event) {
  if (!state.capturing) return;
  event.preventDefault();
  event.stopPropagation();
  if (event.code === 'Escape') {
    stopHotkeyCapture();
    return;
  }
  if (!event.code) return;
  state.hotkey = event.code;
  stopHotkeyCapture();
}

function selectedMicConstraints() {
  if (!state.deviceId) return { audio: true };
  return { audio: { deviceId: { exact: state.deviceId } } };
}

function startLevelMeter(stream) {
  if (!state.levelFill) return () => {};
  const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextCtor) return () => {};

  const context = new AudioContextCtor();
  const analyser = context.createAnalyser();
  analyser.fftSize = 256;
  const source = context.createMediaStreamSource(stream);
  source.connect(analyser);
  const samples = new Uint8Array(analyser.frequencyBinCount);
  let frame = 0;

  const render = () => {
    analyser.getByteTimeDomainData(samples);
    let total = 0;
    for (const sample of samples) {
      const centered = sample - 128;
      total += centered * centered;
    }
    const rms = Math.sqrt(total / samples.length) / 128;
    const width = Math.max(4, Math.min(100, Math.round(rms * 220)));
    state.levelFill.style.width = `${width}%`;
    frame = window.requestAnimationFrame(render);
  };
  render();

  return () => {
    if (frame) window.cancelAnimationFrame(frame);
    try {
      source.disconnect();
    } catch (_) {}
    context.close().catch(() => {});
    state.levelFill.style.width = '0%';
  };
}

function stopStream(stream) {
  if (!stream) return;
  for (const track of stream.getTracks()) track.stop();
}

async function recordMicSample(stream) {
  const recorder = new MediaRecorder(stream);
  const chunks = [];
  recorder.addEventListener('dataavailable', (event) => {
    if (event.data && event.data.size > 0) chunks.push(event.data);
  });
  const stopped = new Promise((resolve) => {
    recorder.addEventListener('stop', resolve, { once: true });
  });
  recorder.start();
  await new Promise((resolve) => window.setTimeout(resolve, MIC_TEST_MS));
  if (recorder.state !== 'inactive') recorder.stop();
  await stopped;
  return new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
}

async function runMicTest() {
  if (state.testing) return;
  state.testing = true;
  if (state.testButton) state.testButton.disabled = true;
  setResult('RECORDING');

  let stream = null;
  let stopMeter = () => {};
  try {
    stream = await navigator.mediaDevices.getUserMedia(selectedMicConstraints());
    stopMeter = startLevelMeter(stream);
    const blob = await recordMicSample(stream);
    stopMeter();
    stopStream(stream);
    stream = null;

    const form = new FormData();
    form.append('file', blob, 'voice-test.webm');
    const startedAt = performance.now();
    const response = await fetch(TRANSCRIBE_URL, {
      method: 'POST',
      credentials: 'same-origin',
      body: form
    });
    const seconds = ((performance.now() - startedAt) / 1000).toFixed(1);
    if (!response.ok) {
      setResult(response.status === 503 ? 'STT OFFLINE' : 'STT ERROR');
      return;
    }
    const payload = await response.json();
    const transcript = String(payload.text || '').trim() || 'NO TRANSCRIPT';
    const engine = payload.engine ? ` · ${payload.engine}` : '';
    setResult(`${transcript}${engine} · ${seconds}s`);
    await populateDevices();
  } catch (_) {
    setResult('MIC TEST FAILED');
  } finally {
    stopMeter();
    stopStream(stream);
    state.testing = false;
    if (state.testButton) state.testButton.disabled = false;
  }
}

function collectChanges() {
  state.deviceId = state.deviceSelect?.value || '';
  state.deviceLabel = selectedDeviceLabel();
  const changes = {};
  if (state.hotkey !== state.original.hotkey) changes.voice_hotkey = state.hotkey;
  if (state.toggle !== state.original.toggle) changes.voice_hotkey_toggle = state.toggle;
  if (state.deviceId !== state.original.deviceId) changes.voice_input_device = state.deviceId;
  if (state.deviceLabel !== state.original.deviceLabel) changes.voice_input_device_label = state.deviceLabel;
  return changes;
}

async function save() {
  const changes = collectChanges();
  if (state.saveButton) state.saveButton.disabled = true;
  try {
    if (Object.keys(changes).length > 0) {
      const response = await fetch(SETTINGS_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(changes)
      });
      if (!response.ok) throw new Error('settings save failed');
    }
    state.original = {
      hotkey: state.hotkey,
      toggle: state.toggle,
      deviceId: state.deviceId,
      deviceLabel: state.deviceLabel
    };
    applyVoicePrefs({ hotkey: state.hotkey, toggle: state.toggle, deviceId: state.deviceId });
    setStatus('SAVED');
  } catch (_) {
    setStatus('SAVE FAILED');
  } finally {
    if (state.saveButton) state.saveButton.disabled = false;
  }
}

export async function open() {
  buildDialog();
  state.dialog.hidden = false;
  setStatus('LOADING');
  setResult('');
  await loadStats();
  await populateDevices();
  renderPrefs();
  setStatus('');
  state.hotkeyButton?.focus();
}

export function close() {
  if (!state.dialog) return;
  if (state.capturing) stopHotkeyCapture();
  state.dialog.hidden = true;
}

document.addEventListener('keydown', (event) => {
  if (event.code === 'Escape' && state.dialog && !state.dialog.hidden && !state.capturing) {
    event.preventDefault();
    close();
  }
});

const voiceSettings = { open, close };
window.voiceSettings = voiceSettings;

for (const button of [
  document.getElementById('audio-voice-settings'),
  document.getElementById('code-voice-settings')
]) {
  if (!button) continue;
  button.addEventListener('click', () => voiceSettings.open());
}
