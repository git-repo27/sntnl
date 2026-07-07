// Live vitals: fills the SYSTEM card from the monitoring collector. The
// Market Brief card/dock are owned by brief.js; wire.js owns jobs/agent cards
// and the ALIVE pill.

const MONITORING_URL = '/api/monitoring/snapshot';
const MONITORING_INTERVAL_MS = 3000;
const MAX_POINTS = 36;

const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const cards = {
  system: card('vital-system')
};

const systemSpark = [];

function card(id) {
  const root = document.getElementById(id);
  if (!root) return null;
  return {
    root,
    value: root.querySelector('.metric-value'),
    delta: root.querySelector('.metric-delta'),
    tag: root.querySelector('.standby-tag'),
    spark: root.querySelector('.sparkline')
  };
}

function setStandby(ref, on) {
  if (!ref) return;
  ref.root.classList.toggle('is-standby', on);
  if (ref.tag) ref.tag.hidden = on ? false : true;
}

function setText(node, text) {
  if (node) node.textContent = text;
}

function setDeltaTone(node, tone) {
  if (!node) return;
  node.classList.remove('is-up', 'is-down');
  if (tone) node.classList.add(tone);
}

function pushPoint(buffer, value) {
  if (!Number.isFinite(value)) return;
  buffer.push(value);
  if (buffer.length > MAX_POINTS) buffer.shift();
}

function drawSpark(svg, buffer) {
  if (!svg) return;
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  if (buffer.length < 2) return;
  const w = 120;
  const h = 32;
  const min = Math.min(...buffer);
  const max = Math.max(...buffer);
  const span = max - min || 1;
  const step = w / (buffer.length - 1);
  const points = buffer.map((v, i) => {
    const x = (i * step).toFixed(1);
    const y = (h - 2 - ((v - min) / span) * (h - 4)).toFixed(1);
    return `${x},${y}`;
  });
  const line = document.createElementNS(svg.namespaceURI, 'polyline');
  line.setAttribute('points', points.join(' '));
  svg.appendChild(line);
}

async function pollMonitoring() {
  const ref = cards.system;
  if (!ref) return;
  try {
    const res = await fetch(MONITORING_URL, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (!res.ok) throw new Error(String(res.status));
    const data = await res.json();
    const sample = data && data.sample;
    if (!data || data.available === false || !sample) {
      setStandby(ref, true);
      return;
    }
    const cpu = sample.cpu && Number(sample.cpu.percent);
    const mem = sample.memory && Number(sample.memory.percent);
    setStandby(ref, false);
    setText(ref.value, Number.isFinite(cpu) ? `${Math.round(cpu)}%` : '--');
    setText(ref.delta, Number.isFinite(mem) ? `RAM ${Math.round(mem)}%` : 'RAM --');
    if (Number.isFinite(cpu)) {
      pushPoint(systemSpark, cpu);
      if (!prefersReducedMotion) drawSpark(ref.spark, systemSpark);
    }
  } catch (_) {
    setStandby(ref, true);
  }
}

function loop(fn, interval) {
  fn();
  window.setInterval(() => {
    if (!document.hidden) fn();
  }, interval);
}

loop(pollMonitoring, MONITORING_INTERVAL_MS);
