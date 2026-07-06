const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
const weekdayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short' });
const monthFormat = new Intl.DateTimeFormat(undefined, { month: 'short' });

function pad(value) {
  return String(value).padStart(2, '0');
}

function renderClock() {
  const now = new Date();
  const clockHours = document.getElementById('clock-hours');
  const clockSeconds = document.getElementById('clock-seconds');
  const clockDate = document.getElementById('clock-date');

  if (clockHours) {
    clockHours.textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
    clockHours.dateTime = now.toISOString();
  }

  if (clockSeconds) {
    clockSeconds.textContent = `:${pad(now.getSeconds())}`;
  }

  if (clockDate) {
    const weekday = weekdayFormat.format(now).toUpperCase();
    const month = monthFormat.format(now).toUpperCase();
    clockDate.textContent = `${weekday} · ${month} ${now.getDate()}`;
    clockDate.dateTime = now.toISOString();
  }
}

function startClock() {
  renderClock();
  const tickMs = reducedMotionQuery.matches ? 1000 : 1000;
  window.setInterval(renderClock, tickMs);
}

startClock();
