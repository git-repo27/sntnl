// Live vitals: fills the SYSTEM card from the monitoring collector and the
// MARKET card from the market providers. Both degrade to their STANDBY state
// when their backend is unavailable, so the HUD never shows a dead metric.
// wire.js owns jobs/agent cards and the ALIVE pill; this module owns system+market.

const MONITORING_URL = '/api/monitoring/snapshot';
const QUOTES_URL = '/api/market/quotes';
const MONITORING_INTERVAL_MS = 3000;
const MARKET_INTERVAL_MS = 30000;
const MAX_POINTS = 36;

const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const cards = {
  system: card('vital-system'),
  market: card('vital-market')
};

const systemSpark = [];
const marketSpark = [];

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

function formatPrice(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '--';
  if (Math.abs(n) >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  if (Math.abs(n) >= 1) return n.toFixed(2);
  return n.toPrecision(4);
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

async function pollMarket() {
  const ref = cards.market;
  if (!ref) return;
  try {
    const res = await fetch(QUOTES_URL, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (!res.ok) throw new Error(String(res.status));
    const data = await res.json();
    const quotes = Array.isArray(data && data.quotes) ? data.quotes : [];
    const quote = quotes.find((q) => q && q.latest && !q.error) || quotes[0];
    if (!quote || !quote.latest || quote.error) {
      setStandby(ref, true);
      return;
    }
    const price = Number(quote.latest.c);
    const delta = Number(quote.delta_pct);
    setStandby(ref, false);
    const head = ref.root.querySelector('.metric-head span');
    if (head && quote.symbol) setText(head, String(quote.symbol).replace('KRAKEN:', ''));
    setText(ref.value, formatPrice(price));
    if (Number.isFinite(delta)) {
      const sign = delta >= 0 ? '+' : '';
      setText(ref.delta, `${sign}${delta.toFixed(2)}%`);
      setDeltaTone(ref.delta, delta >= 0 ? 'is-up' : 'is-down');
    } else {
      setText(ref.delta, 'FLAT');
      setDeltaTone(ref.delta, null);
    }
    if (Number.isFinite(price)) {
      pushPoint(marketSpark, price);
      if (!prefersReducedMotion) drawSpark(ref.spark, marketSpark);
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
loop(pollMarket, MARKET_INTERVAL_MS);
