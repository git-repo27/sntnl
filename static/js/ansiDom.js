const TRUECOLOR_CLASSES = {
  '38;2;0;210;85': 'ansi-green',
  '38;2;215;55;55': 'ansi-red',
  '38;2;255;215;0': 'ansi-yellow',
  '38;2;85;95;85': 'ansi-gray',
  '38;2;185;195;185': 'ansi-white',
  '38;2;130;255;130': 'ansi-lime',
  '38;2;255;105;105': 'ansi-rose',
  '38;2;135;145;135': 'ansi-lgray',
};

const TRUECOLOR_BG_CLASSES = {
  '48;2;36;40;36': 'ansi-bg-dark',
};

const STANDARD_FG_CLASSES = {
  30: 'ansi-black',
  31: 'ansi-red',
  32: 'ansi-green',
  33: 'ansi-yellow',
  34: 'ansi-blue',
  35: 'ansi-magenta',
  36: 'ansi-cyan',
  37: 'ansi-white',
  90: 'ansi-bright-black',
  91: 'ansi-bright-red',
  92: 'ansi-bright-green',
  93: 'ansi-bright-yellow',
  94: 'ansi-bright-blue',
  95: 'ansi-bright-magenta',
  96: 'ansi-bright-cyan',
  97: 'ansi-bright-white',
};

const STANDARD_BG_CLASSES = {
  40: 'ansi-bg-black',
  41: 'ansi-bg-red',
  42: 'ansi-bg-green',
  43: 'ansi-bg-yellow',
  44: 'ansi-bg-blue',
  45: 'ansi-bg-magenta',
  46: 'ansi-bg-cyan',
  47: 'ansi-bg-white',
  100: 'ansi-bg-bright-black',
  101: 'ansi-bg-bright-red',
  102: 'ansi-bg-bright-green',
  103: 'ansi-bg-bright-yellow',
  104: 'ansi-bg-bright-blue',
  105: 'ansi-bg-bright-magenta',
  106: 'ansi-bg-bright-cyan',
  107: 'ansi-bg-bright-white',
};

const ANSI_256_FG_CLASSES = {
  0: 'ansi-black',
  1: 'ansi-red',
  2: 'ansi-green',
  3: 'ansi-yellow',
  4: 'ansi-blue',
  5: 'ansi-magenta',
  6: 'ansi-cyan',
  7: 'ansi-white',
  8: 'ansi-bright-black',
  9: 'ansi-bright-red',
  10: 'ansi-bright-green',
  11: 'ansi-bright-yellow',
  12: 'ansi-bright-blue',
  13: 'ansi-bright-magenta',
  14: 'ansi-bright-cyan',
  15: 'ansi-bright-white',
};

const ANSI_256_BG_CLASSES = {
  0: 'ansi-bg-black',
  1: 'ansi-bg-red',
  2: 'ansi-bg-green',
  3: 'ansi-bg-yellow',
  4: 'ansi-bg-blue',
  5: 'ansi-bg-magenta',
  6: 'ansi-bg-cyan',
  7: 'ansi-bg-white',
  8: 'ansi-bg-bright-black',
  9: 'ansi-bg-bright-red',
  10: 'ansi-bg-bright-green',
  11: 'ansi-bg-bright-yellow',
  12: 'ansi-bg-bright-blue',
  13: 'ansi-bg-bright-magenta',
  14: 'ansi-bg-bright-cyan',
  15: 'ansi-bg-bright-white',
};

const CSI_RE = /\x1b\[([0-9;?]*)([@-~])/g;

function resetState(state) {
  state.fg = '';
  state.bg = '';
  state.styles.clear();
}

function numericCode(value) {
  if (!/^\d+$/.test(value || '')) return null;
  return Number(value);
}

function appendText(fragment, text, state) {
  if (!text) return;
  const span = document.createElement('span');
  const classes = [state.fg, state.bg, ...state.styles].filter(Boolean);
  if (classes.length) span.classList.add(...classes);
  span.textContent = text;
  fragment.append(span);
}

function applySgr(params, state) {
  const codes = params ? params.split(';') : ['0'];
  if (codes.length === 0) codes.push('0');
  for (let i = 0; i < codes.length; i += 1) {
    const raw = codes[i] || '0';
    const code = numericCode(raw);
    if (code === null) continue;
    if (code === 0) {
      resetState(state);
    } else if (code === 1) {
      state.styles.add('ansi-bold');
    } else if (code === 2) {
      state.styles.add('ansi-dim');
    } else if (code === 22) {
      state.styles.delete('ansi-bold');
      state.styles.delete('ansi-dim');
    } else if (code === 39) {
      state.fg = '';
    } else if (code === 49) {
      state.bg = '';
    } else if (STANDARD_FG_CLASSES[code]) {
      state.fg = STANDARD_FG_CLASSES[code];
    } else if (STANDARD_BG_CLASSES[code]) {
      state.bg = STANDARD_BG_CLASSES[code];
    } else if (code === 38 && codes[i + 1] === '2') {
      const key = codes.slice(i, i + 5).join(';');
      state.fg = TRUECOLOR_CLASSES[key] || '';
      i += 4;
    } else if (code === 48 && codes[i + 1] === '2') {
      const key = codes.slice(i, i + 5).join(';');
      state.bg = TRUECOLOR_BG_CLASSES[key] || '';
      i += 4;
    } else if (code === 38 && codes[i + 1] === '5') {
      const color = numericCode(codes[i + 2]);
      state.fg = ANSI_256_FG_CLASSES[color] || '';
      i += 2;
    } else if (code === 48 && codes[i + 1] === '5') {
      const color = numericCode(codes[i + 2]);
      state.bg = ANSI_256_BG_CLASSES[color] || '';
      i += 2;
    }
  }
}

export function renderAnsiToDom(container, value) {
  if (!container) return;
  const text = String(value || '');
  const fragment = document.createDocumentFragment();
  const state = { fg: '', bg: '', styles: new Set() };
  let cursor = 0;

  for (const match of text.matchAll(CSI_RE)) {
    appendText(fragment, text.slice(cursor, match.index), state);
    if (match[2] === 'm') applySgr(match[1], state);
    cursor = match.index + match[0].length;
  }
  appendText(fragment, text.slice(cursor), state);
  container.replaceChildren(fragment);
}
