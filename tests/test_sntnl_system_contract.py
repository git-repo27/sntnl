"""HUD SYSTEM monitor dock contract pins."""

from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_VITALS_JS = _REPO / "static" / "sntnl" / "js" / "vitals.js"
_SYSTEM_JS = _REPO / "static" / "sntnl" / "js" / "system.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_system_markup_wires_card_and_glass_dock():
    html = _src(_HTML)

    assert '<button id="vital-system"' in html
    assert 'aria-controls="system-dock-panel"' in html
    for marker in (
        'id="system-dock"',
        'id="system-dock-panel"',
        'id="system-dock-close"',
        'id="system-host-select"',
        '<option value="thinkpad">THINKPAD</option>',
        '<option value="4070">4070</option>',
        'id="system-summary-cpu"',
        'id="system-summary-memory"',
        'id="system-summary-gpu"',
        'id="system-top-cpu"',
        'id="system-top-gpu"',
        'id="system-note"',
        'src="/static/sntnl/js/system.js"',
    ):
        assert marker in html


def test_vitals_js_no_longer_owns_system_card():
    src = _src(_VITALS_JS)

    assert "card('vital-system')" not in src
    assert "/api/monitoring/snapshot" not in src
    assert "systemSpark" not in src
    assert "pollMonitoring" not in src


def test_system_module_polls_only_when_dock_is_open_and_cleans_up():
    src = _src(_SYSTEM_JS)

    assert "const SYSTEM_REFRESH_MS = 10000;" in src
    assert "const LOCAL_METRICS_URL = '/api/monitoring/snapshot';" in src
    assert "const REMOTE_METRICS_URL = '/api/host/4070/metrics';" in src
    assert "function openSystemDock()" in src
    assert "function closeSystemDock()" in src
    assert "state.refreshTimer = window.setInterval(loadDockMetrics, SYSTEM_REFRESH_MS);" in src
    assert "window.clearInterval(state.refreshTimer);" in src
    assert "state.refreshTimer = 0;" in src
    assert "refs.dock.hidden = false;" in src
    assert "refs.dock.hidden = true;" in src


def test_system_module_two_tap_kill_and_safe_dom_contract():
    src = _src(_SYSTEM_JS)

    assert "button.textContent = '\\u00d7';" in src
    assert "button.textContent = 'CONFIRM';" in src
    assert "row.classList.add('is-armed');" in src
    assert "window.setTimeout(() => disarmProcessKill(row, button, pid), 3000);" in src
    assert "fetch(`/api/host/processes/${encodeURIComponent(String(pid))}/kill`, {" in src
    assert "fetch('/api/host/4070/kill', {" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert "body: JSON.stringify({ pid })" in src
    assert "iGPU \\u2014 no per-process GPU stats" in src
    assert ".innerHTML" not in src


def test_system_styles_cover_dock_tables_offline_and_armed_states():
    css = _src(_CSS)

    for selector in (
        ".system-dock",
        ".system-dock-panel",
        ".system-dock-header",
        ".system-summary-strip",
        ".system-table",
        ".system-process-row.is-armed",
        ".system-process-row.is-killing",
        ".system-host-select.is-offline",
        ".system-note",
    ):
        assert selector in css
