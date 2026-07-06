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

function classicMode() {
  clickModeToward('classic');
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

function runMarketBrief() {
  // Deterministic server-side brief → note in the Second Brain trail.
  // Fire-and-forget: the trail refresh shows the result on its next poll.
  fetch(BRIEF_URL, { method: 'POST', credentials: 'same-origin' }).catch(() => {});
}

export const COMMANDS = [
  { phrase: 'open code', label: 'OPEN CODE', run: openCode },
  { phrase: 'close code', label: 'CLOSE CODE', run: closeCode },
  { phrase: 'open terminal', label: 'OPEN TERMINAL', run: openTerminal },
  { phrase: 'close terminal', label: 'CLOSE TERMINAL', run: closeTerminal },
  { phrase: 'focused mode', label: 'FOCUSED MODE', run: focusedMode },
  { phrase: 'classic mode', label: 'CLASSIC MODE', run: classicMode },
  { phrase: 'theme cyan', label: 'THEME CYAN', run: themeCyan },
  { phrase: 'theme classic', label: 'THEME CLASSIC', run: themeClassic },
  { phrase: 'market brief', label: 'MARKET BRIEF', run: runMarketBrief }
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
  return best;
}

export function executeVoiceCommand(command) {
  if (command?.run) command.run();
}
