"""HUD uplinks host-panel contract pins."""

from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_WIRE_JS = _REPO / "static" / "sntnl" / "js" / "wire.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_uplinks_markup_contains_collapsed_host_subsections():
    html = _src(_HTML)
    uplinks = html[html.index('id="uplinks"') : html.index("</aside>", html.index('id="uplinks"'))]

    for marker in (
        'id="uplinks-list"',
        'id="uplinks-providers"',
        'id="uplinks-containers"',
        'id="uplinks-containers-toggle"',
        'aria-controls="uplinks-containers-body"',
        'id="uplinks-containers-body"',
        'id="uplinks-ports"',
        'id="uplinks-ports-toggle"',
        'aria-controls="uplinks-ports-body"',
        'id="uplinks-ports-body"',
    ):
        assert marker in uplinks
    assert uplinks.count('aria-expanded="false"') >= 2
    assert uplinks.count("hidden") >= 2


def test_uplinks_fetches_only_when_expanded_and_clears_timers_on_collapse():
    src = _src(_WIRE_JS)

    assert "const HOST_REFRESH_MS = 20000;" in src
    assert "fetch('/api/host/containers'" in src
    assert "fetch('/api/host/ports'" in src
    assert "function startUplinkPanel(kind)" in src
    assert "function stopUplinkPanel(kind)" in src
    assert "if (!panel || panel.expanded) return;" in src
    assert "panel.timer = window.setInterval(() => loadUplinkPanel(kind), HOST_REFRESH_MS);" in src
    assert "window.clearInterval(panel.timer);" in src
    assert "panel.timer = 0;" in src
    assert "if (panel.expanded) {" in src
    assert "stopUplinkPanel(kind);" in src


def test_container_stop_confirm_is_armed_and_validated_from_rendered_row_name():
    src = _src(_WIRE_JS)

    assert "separator.textContent = DOT;" in src
    assert "button.textContent = '\\u00d7';" in src
    assert "button.textContent = 'CONFIRM';" in src
    assert "row.classList.add('is-armed');" in src
    assert "window.setTimeout(() => disarmContainerStop(row, button, name), 3000);" in src
    assert "status.textContent = 'STOPPING\\u2026';" in src
    assert "fetch(`/api/host/containers/${encodeURIComponent(name)}/stop`, {" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert ".innerHTML" not in src


def test_port_rows_badge_non_loopback_exposure():
    src = _src(_WIRE_JS)

    assert "if (!port.loopback) {" in src
    assert "badge.textContent = 'EXPOSED';" in src
    assert "row.classList.add('is-exposed');" in src
    assert "meta.textContent = `:${portNumber} ${DOT} ${processName}`;" in src


def test_uplinks_styles_cover_danger_states_and_badges():
    css = _src(_CSS)

    for selector in (
        ".uplink-subsection",
        ".uplink-subsection-toggle",
        ".uplink-host-row",
        ".uplink-host-row.is-armed",
        ".uplink-host-row.is-stopping",
        ".uplink-host-row.is-exposed",
        ".uplink-badge.is-danger",
    ):
        assert selector in css
