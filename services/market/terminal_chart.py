"""
Terminal Trading Chart
Based on the concept by Fabrizio Schiavi (fsd.it)
https://github.com/fabrizioschiavi/terminal-trading-chart

- Y-axis: real asset prices
- Each column occupies only the H-L range of the candle
- Cells in range: sell (red, bottom) / buy (green, top)
  with glyph determined by component volume vs median
- 3 dates on X-axis: start / middle / end of period

This is a pure renderer version of the terminal chart demo that does not
perform network calls and does not print directly.
"""

from __future__ import annotations

import datetime
import random
import re

from typing import Iterable


# ANSI colours
RESET = "\033[0m"
BOLD = "\033[1m"
FG_GREEN = "\033[38;2;0;210;85m"
FG_RED = "\033[38;2;215;55;55m"
FG_YELLOW = "\033[38;2;255;215;0m"
FG_GRAY = "\033[38;2;85;95;85m"
FG_WHITE = "\033[38;2;185;195;185m"
FG_LIME = "\033[38;2;130;255;130m"
FG_ROSE = "\033[38;2;255;105;105m"
FG_LGRAY = "\033[38;2;135;145;135m"
BG_DARK = "\033[48;2;36;40;36m"


# Unicode glyphs
DOT = "\u22c5"
BULLET = "\u2219"
BAR_THIN = "\u2502"
BAR_MED = "\u2503"
BAR_THICK = "\u2588"


def glyph_for_vol(volume: float, median_vol: float) -> str:
    """Glyph based on total volume vs global median."""
    if median_vol <= 0:
        return BAR_THIN
    ratio = volume / median_vol
    if ratio >= 3.0:
        return BAR_THICK
    if ratio >= 2.0:
        return BAR_MED
    return BAR_THIN


def sell_buy_split(open_price: float, high: float, low: float, close: float):
    """Return (sell_fraction, buy_fraction) from close position within H-L range."""
    rng = high - low
    if rng < 1e-12:
        return 0.5, 0.5
    buy_frac = (close - low) / rng
    sell_frac = 1.0 - buy_frac
    return sell_frac, buy_frac


def find_resistance_support(rows: Iterable[tuple]) -> tuple[float | None, float | None]:
    """Return (resistance_price, support_price) from swing points."""
    rows = list(rows)
    if not rows:
        return None, None

    highs = [r[2] for r in rows]
    lows = [r[3] for r in rows]
    n = 5
    if len(rows) < 2 * n + 1:
        return None, None

    best_res = (0.0, None)
    best_sup = (0.0, None)
    for i in range(n, len(rows) - n):
        wh = highs[i - n : i] + highs[i + 1 : i + n + 1]
        wl = lows[i - n : i] + lows[i + 1 : i + n + 1]
        if highs[i] > max(wh):
            p = highs[i] - max(wh)
            if p > best_res[0]:
                best_res = (p, highs[i])
        if lows[i] < min(wl):
            p = min(wl) - lows[i]
            if p > best_sup[0]:
                best_sup = (p, lows[i])
    return best_res[1], best_sup[1]


def median(values: Iterable[float]) -> float:
    values = sorted(values)
    n = len(values)
    if n == 0:
        return 1.0
    mid = n // 2
    return (values[mid] + values[~mid]) / 2.0


def auto_dec(price_max: float) -> int:
    if price_max < 0.1:
        return 6
    if price_max < 1:
        return 5
    if price_max < 10:
        return 4
    if price_max < 1000:
        return 2
    return 0


def _date_formatter(dates, interval: str = "1d"):
    is_intraday = False
    interval = interval.strip().lower()
    num = ""
    unit = ""
    for ch in interval:
        if ch.isdigit():
            num += ch
        else:
            unit += ch

    if unit in ("m", "h") or interval in ("1h", "60m", "90m"):
        is_intraday = True

    def fmt_year(d):
        return str(d.year)

    def fmt_month(d):
        return f"{d.year:04d}-{d.month:02d}-01"

    multi_day = False
    if is_intraday and len(dates) > 1:
        try:
            days = {(d.year, d.month, d.day) for d in dates}
            multi_day = len(days) > 1
        except AttributeError:
            multi_day = False

    def fmt_intraday(d):
        if multi_day:
            return f"{d.month:02d}-{d.day:02d} {d.hour:02d}:{d.minute:02d}"
        return f"{d.hour:02d}:{d.minute:02d}"

    if is_intraday:
        fmt_fn = fmt_intraday
    else:
        first, last = dates[0], dates[-1]
        try:
            span_days = (last - first).days
        except TypeError:
            span_days = 9999
        fmt_fn = fmt_year if span_days >= 400 else fmt_month

    def safe_fmt(d):
        try:
            return fmt_fn(d)
        except AttributeError:
            return str(d)[:10]

    return safe_fmt


def _date_axis(dates, axis_w, cols, interval: str = "1d", *, color: bool = True):
    safe_fmt = _date_formatter(dates, interval)
    left = safe_fmt(dates[0])
    mid = safe_fmt(dates[len(dates) // 2])
    right = safe_fmt(dates[-1])

    left_pos = 0
    mid_pos = (len(dates) // 2) * 2
    right_pos = (len(dates) - 1) * 2

    total_chars = cols * 2
    row = [" "] * total_chars

    def place(pos, text):
        for i, ch in enumerate(text):
            idx = pos + i
            if 0 <= idx < total_chars:
                row[idx] = ch

    place(left_pos, left)
    place(mid_pos - len(mid) // 2, mid)
    place(right_pos - len(right) + 1, right)

    prefix = " " * (axis_w + 1)
    axis = prefix + "".join(row)
    if not color:
        return axis
    return BG_DARK + FG_LGRAY + axis + RESET


def _legend(lines: list[str], top_labels=None, *, color: bool = True):
    bar_chars = (BAR_THIN, BAR_MED, BAR_THICK)
    bullet = BULLET
    if color:
        R, G, L, Y = FG_RED, FG_GREEN, FG_LGRAY, FG_YELLOW
    else:
        R = G = L = Y = ""

    def row(sym, s_label, b_label):
        return f"{R}{sym} {L}{s_label.ljust(40)}{G}{sym} {L}{b_label}{RESET}"

    if top_labels:
        vol_line = f"  {L}Highest volume: {Y}{'  '.join(top_labels)}{L}"
    else:
        vol_line = (
            f"  {G}GREEN ↑{L} = buying (top)        "
            f"{R}RED ↓{L} = selling (bottom)"
        )

    lines.extend(
        [
            BG_DARK + RESET if color else "",
            vol_line,
            "",
            row(bar_chars[0], "normal volume   (< 2× median)", "normal volume   (< 2× median)"),
            row(bar_chars[1], "high volume     (≥ 2× median)", "high volume     (≥ 2× median)"),
            row(bar_chars[2], "very high volume(≥ 3× median)", "very high volume(≥ 3× median)"),
            "",
            f"{BG_DARK if color else ''}{L}{bullet} resistance / support     {DOT} grid points{RESET if color else ''}",
            f"{BG_DARK if color else ''}{L}© Fabrizio Schiavi fsd.it  |  Python implementation{RESET if color else ''}",
            "",
        ]
    )


def _strip_ansi(value: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", value)


def render_chart(
    rows,
    *,
    ticker: str = "",
    chart_height: int = 32,
    interval: str = "1d",
    width: int | None = None,
    color: bool = True,
) -> str:
    """Render an OHLCV sequence into a terminal chart string."""
    if chart_height <= 0:
        return ""

    rows = list(rows)
    if not rows:
        return ""

    terminal_width = 120 if width is None else max(0, int(width))
    chart_width = min(len(rows), max(1, (terminal_width - 12) // 2))
    rows = rows[-chart_width:]

    dates = [r[0] for r in rows]
    opens = [float(r[1]) for r in rows]
    highs = [float(r[2]) for r in rows]
    lows = [float(r[3]) for r in rows]
    closes = [float(r[4]) for r in rows]
    volumes = [float(r[5]) for r in rows]

    price_max = max(highs)
    price_min = min(lows)
    price_range = price_max - price_min or 1e-9
    step = price_range / chart_height
    vol_med = median(volumes)
    dec = auto_dec(price_max)
    fmt = f"{{:.{dec}f}}"
    axis_w = len(fmt.format(price_max)) + 1
    resistance, support = find_resistance_support(rows)

    def price_to_row(price: float) -> int:
        row = int((price_max - price) / price_range * chart_height)
        return max(0, min(chart_height - 1, row))

    cols = len(rows)
    grid: list[list[tuple[str, str]]] = [[(DOT, FG_GRAY)] * cols for _ in range(chart_height)]

    for col, (open_price, high, low, close, volume) in enumerate(
        zip(opens, highs, lows, closes, volumes)
    ):
        sell_frac, buy_frac = sell_buy_split(open_price, high, low, close)
        glyph = glyph_for_vol(volume, vol_med)
        row_h = price_to_row(high)
        row_l = price_to_row(low)
        total_cells = row_l - row_h + 1
        if total_cells < 1:
            total_cells = 1

        buy_cells = max(1, round(buy_frac * total_cells))
        if total_cells > 1:
            buy_cells = min(buy_cells, total_cells - 1)
        sell_cells = total_cells - buy_cells

        for row_idx in range(row_h, row_l + 1):
            if row_idx - row_h < buy_cells:
                grid[row_idx][col] = (glyph, FG_GREEN)
            else:
                grid[row_idx][col] = (glyph, FG_RED)

    lines: list[str] = []
    header = f" {ticker}  (last {len(rows)} bars)"
    if color:
        lines.append(BG_DARK + FG_YELLOW + BOLD + header + RESET)
    else:
        lines.append(header)
    lines.append("")

    for row_idx in range(chart_height):
        row_price = price_max - row_idx * step
        if row_idx == 0:
            lbl_col = FG_LIME
        elif row_idx == chart_height - 1:
            lbl_col = FG_ROSE
        else:
            lbl_col = FG_WHITE

        label = fmt.format(row_price).rjust(axis_w)
        if color:
            line_parts = [BG_DARK + lbl_col + label + " " + RESET + BG_DARK]
        else:
            line_parts = [label + " "]

        near_res = resistance is not None and abs(row_price - resistance) < step * 0.6
        near_sup = support is not None and abs(row_price - support) < step * 0.6

        for col in range(cols):
            ch, color_code = grid[row_idx][col]
            if (near_res or near_sup) and ch == DOT:
                ch = BULLET
                color_code = FG_GRAY
            if color:
                line_parts.append(color_code + ch + " ")
            else:
                line_parts.append(ch + " ")

        if color:
            line_parts.append(RESET)
        lines.append("".join(line_parts))

    lines.append(_date_axis(dates, axis_w, cols, interval, color=color))
    lines.append("")

    top_labels = []
    fmt_date_label = _date_formatter(dates, interval)
    for volume, date in sorted(zip(volumes, dates), key=lambda pair: pair[0], reverse=True):
        label = fmt_date_label(date)
        if label not in top_labels:
            top_labels.append(label)
        if len(top_labels) == 3:
            break
    _legend(lines, top_labels=top_labels, color=color)

    output = "\n".join(lines)
    if color:
        return output
    return _strip_ansi(output)


def demo_rows(n: int = 60, seed: int = 7):
    """Deterministic synthetic BTC-EUR-like rows."""
    random.seed(seed)
    price = 46_000.0
    rows = []
    base_vol = 12_000
    date = datetime.date(2026, 1, 2)
    for _ in range(n):
        open_price = price
        drift = random.uniform(-800, 800)
        rng = random.uniform(300, 1800)
        high = open_price + rng * random.uniform(0.3, 1.0)
        low = open_price - rng * random.uniform(0.3, 1.0)
        close = max(low + 50, min(high - 50, open_price + drift))
        volume = int(base_vol * random.choice([0.5, 0.7, 0.8, 1.0, 1.0, 1.2, 1.5, 2.0, 2.2, 3.0, 3.5]))
        rows.append((date, open_price, high, low, close, volume))
        price = close
        date += datetime.timedelta(days=1)
    return rows
