import datetime
import importlib.util
import re
from pathlib import Path


_CHART_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "services"
    / "market"
    / "terminal_chart.py"
)
_SPEC = importlib.util.spec_from_file_location("sntnl_market_terminal_chart", _CHART_MODULE_PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_render_chart_deterministic_lines_and_dates():
    rows = _MODULE.demo_rows()
    chart_height = 32
    rendered = _MODULE.render_chart(
        rows,
        ticker="DEMO",
        chart_height=chart_height,
        interval="1d",
        width=120,
        color=False,
    )
    lines = rendered.splitlines()

    assert len(lines) == chart_height + 13

    expected = _MODULE.render_chart(
        rows,
        ticker="DEMO",
        chart_height=chart_height,
        interval="1d",
        width=120,
        color=False,
    )
    assert rendered == expected
    assert lines[0].startswith(" DEMO  (last")

    axis_line = lines[chart_height + 2]
    safe_fmt = _MODULE._date_formatter([row[0] for row in rows[-54:]], "1d")
    start_label = safe_fmt(rows[-54][0])
    mid_label = safe_fmt(rows[-27][0]) if len(rows[-54:]) >= 54 else safe_fmt(rows[-1][0])
    end_label = safe_fmt(rows[-1][0])
    labels = re.findall(r"\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}-?|\d{2}:\d{2}", axis_line)
    assert start_label in labels
    assert mid_label in labels
    assert end_label in labels


def test_render_chart_color_modes():
    rows = _MODULE.demo_rows(12)
    plain = _MODULE.render_chart(rows, chart_height=16, color=False)
    colored = _MODULE.render_chart(rows, chart_height=16, color=True)

    assert not re.search(r"\x1b\[[0-9;]*m", plain)
    assert re.search(r"\x1b\[[0-9;]*m", colored)


def test_render_chart_volume_glyph_thresholds():
    base = datetime.date(2026, 1, 1)
    rows = [
        (base, 100.0, 110.0, 90.0, 105.0, 100.0),
        (base + datetime.timedelta(days=1), 101.0, 111.0, 91.0, 106.0, 220.0),
        (base + datetime.timedelta(days=2), 102.0, 112.0, 92.0, 107.0, 100.0),
    ]
    rendered = _MODULE.render_chart(rows, chart_height=10, width=30, color=False)
    assert _MODULE.BAR_THICK in rendered


def test_find_resistance_support_detects_plausible_swings():
    rows = []
    base = datetime.date(2026, 1, 1)
    for i in range(11):
        if i == 5:
            high = 100.0
            low = 40.0
        else:
            high = 60.0 + i
            low = 50.0 + i
        open_price = (high + low) / 2.0
        close = open_price
        rows.append((base + datetime.timedelta(days=i), open_price, high, low, close, 1.0))

    resistance, support = _MODULE.find_resistance_support(rows)
    assert resistance == 100.0
    assert support == 40.0


def test_render_chart_tiny_inputs_and_zero_range():
    for row_count in (1, 2, 3):
        rows = []
        base = datetime.date(2026, 1, 1)
        for idx in range(row_count):
            value = 100.0 + idx
            rows.append((base + datetime.timedelta(days=idx), value, value + 1, value - 1, value, 100.0))
        rendered = _MODULE.render_chart(rows, chart_height=8, width=40, color=False)
        lines = rendered.splitlines()
        assert len(lines) == 8 + 13
        assert _MODULE.DOT in rendered

    zero_range_rows = [(base := datetime.date(2026, 2, 1), 100.0, 100.0, 100.0, 100.0, 123.0)]
    rendered = _MODULE.render_chart(zero_range_rows, chart_height=8, width=40, color=False)
    lines = rendered.splitlines()
    assert len(lines) == 8 + 13
    assert _MODULE.DOT in rendered or _MODULE.BAR_THICK in rendered or _MODULE.BAR_MED in rendered
