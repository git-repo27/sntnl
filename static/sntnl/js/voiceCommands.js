import { runVoiceSearch } from './brainSearch.js';

function normalize(text) {
  return String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9 ]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function codePanelOpen() {
  const panel = document.getElementById('code-panel');
  return Boolean(panel && !panel.hidden);
}

function openCode() {
  if (!codePanelOpen()) {
    document.getElementById('code-toggle')?.click();
  }
}

function closeCode() {
  if (codePanelOpen()) {
    document.getElementById('code-close')?.click();
  }
}

function openTerminal() {
  if (window.sntnlTerminalDock?.isOpen?.() === false) {
    window.sntnlTerminalDock.open();
  }
}

function closeTerminal() {
  if (window.sntnlTerminalDock?.isOpen?.() === true) {
    window.sntnlTerminalDock.close();
  }
}

function clickModeToward(target) {
  const toggle = document.getElementById('mode-toggle');
  if (!toggle) return;
  const label = normalize(toggle.getAttribute('aria-label'));
  if (label.includes('switch') && label.includes(target) && label.includes('workspace')) {
    toggle.click();
  }
}

function focusedMode() {
  clickModeToward('focused');
}

function themeCyan() {
  if (window.sntnlTheme?.current?.() !== 'cyan') {
    window.sntnlTheme.apply('cyan');
  }
}

function themeClassic() {
  if (window.sntnlTheme?.current?.() !== 'amber') {
    window.sntnlTheme.apply('amber');
  }
}

const BRIEF_URL = '/api/sntnl/brief/run';
const RESEARCH_URL = '/api/research/start';

export async function runMarketBrief() {
  // Deterministic server-side brief → note in the Second Brain trail.
  try {
    const response = await fetch(BRIEF_URL, {
      method: 'POST',
      credentials: 'same-origin'
    });
    if (response.ok) {
      return { ok: true, label: 'MARKET BRIEF', ack: 'market brief started' };
    }
    if (response.status === 409) {
      return { ok: false, label: 'BRIEF RUNNING', ack: 'brief already running' };
    }
  } catch (_) {}
  return { ok: false, label: 'BRIEF FAILED', ack: 'brief failed' };
}

export async function runDeepResearch(topic) {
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

export async function runBrainVoiceSearch(capture) {
  const query = String(capture || '').trim();
  if (await runVoiceSearch(query)) {
    return { ok: true, label: 'SEARCH BRAIN', ack: 'searching' };
  }
  return { ok: false, label: 'SEARCH FAILED', ack: 'search failed' };
}

// Hardcoded spoken reply — matched like any command, so it skips the
// model round trip entirely and speaks the moment the transcript lands.
// "Sentinel", not "S.N.T.N.L" — the letter-by-letter form is all hard stops
// when spoken by TTS (operator request 2026-07-07).
export const SELF_INTRO =
  "I'm Sentinel — guardian, secretary, and the only member of staff who " +
  "lives inside the graphics card. Everything I hear, think, and say stays " +
  "in this room. Tea, regrettably, remains beyond my capabilities.";

export const COMMANDS = [
  { phrase: 'open code', label: 'OPEN CODE', run: openCode },
  { phrase: 'close code', label: 'CLOSE CODE', run: closeCode },
  { phrase: 'open terminal', label: 'OPEN TERMINAL', run: openTerminal },
  { phrase: 'close terminal', label: 'CLOSE TERMINAL', run: closeTerminal },
  { phrase: 'focused mode', label: 'FOCUSED MODE', run: focusedMode },
  { phrase: 'theme cyan', label: 'THEME CYAN', run: themeCyan },
  { phrase: 'theme classic', label: 'THEME CLASSIC', run: themeClassic },
  { phrase: 'market brief', label: 'MARKET BRIEF', run: runMarketBrief },
  { phrase: 'tell me about yourself', label: 'INTRODUCTION', say: SELF_INTRO },
  { phrase: 'introduce yourself', label: 'INTRODUCTION', say: SELF_INTRO }
];

export const PREFIX_COMMANDS = [
  { prefix: 'deep research', label: 'DEEP RESEARCH', run: runDeepResearch },
  { prefix: 'search brain', label: 'SEARCH BRAIN', run: runBrainVoiceSearch }
];

export function matchVoiceCommand(transcript) {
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

export function executeVoiceCommand(match) {
  if (!match?.command?.run) return null;
  return match.command.run(match.capture);
}
