import { subscribe, getSnapshot } from './state.js';

const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
const weekdayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short' });
const monthFormat = new Intl.DateTimeFormat(undefined, { month: 'short' });
const weekdayFormatUTC = new Intl.DateTimeFormat(undefined, { weekday: 'short', timeZone: 'UTC' });
const monthFormatUTC = new Intl.DateTimeFormat(undefined, { month: 'short', timeZone: 'UTC' });

// When the server snapshot supplies its wall clock, render from it instead of
// the browser's Date — privacy.resistFingerprinting spoofs the JS timezone to
// UTC, but this HUD should show the host machine's local time. The server's
// tz offset is folded into the epoch, so UTC getters read as host-local.
let serverOffsetMs = null;

function adoptServerClock(snapshot) {
  const clock = snapshot && snapshot.clock;
  if (!clock || typeof clock.epoch_ms !== 'number' || typeof clock.tz_offset_min !== 'number') {
    return;
  }
  serverOffsetMs = (clock.epoch_ms + clock.tz_offset_min * 60000) - Date.now();
}

function pad(value) {
  return String(value).padStart(2, '0');
}

function renderClock() {
  const serverBased = serverOffsetMs !== null;
  const now = serverBased ? new Date(Date.now() + serverOffsetMs) : new Date();
  const clockHours = document.getElementById('clock-hours');
  const clockSeconds = document.getElementById('clock-seconds');
  const clockDate = document.getElementById('clock-date');

  const hours = serverBased ? now.getUTCHours() : now.getHours();
  const minutes = serverBased ? now.getUTCMinutes() : now.getMinutes();
  const seconds = serverBased ? now.getUTCSeconds() : now.getSeconds();
  const dayOfMonth = serverBased ? now.getUTCDate() : now.getDate();

  if (clockHours) {
    clockHours.textContent = `${pad(hours)}:${pad(minutes)}`;
    clockHours.dateTime = now.toISOString();
  }

  if (clockSeconds) {
    clockSeconds.textContent = `:${pad(seconds)}`;
  }

  if (clockDate) {
    const weekday = (serverBased ? weekdayFormatUTC : weekdayFormat).format(now).toUpperCase();
    const month = (serverBased ? monthFormatUTC : monthFormat).format(now).toUpperCase();
    clockDate.textContent = `${weekday} · ${month} ${dayOfMonth}`;
    clockDate.dateTime = now.toISOString();
  }
}

function startClock() {
  adoptServerClock(getSnapshot());
  subscribe('state', adoptServerClock);
  renderClock();
  const tickMs = reducedMotionQuery.matches ? 1000 : 1000;
  window.setInterval(renderClock, tickMs);
}

startClock();
