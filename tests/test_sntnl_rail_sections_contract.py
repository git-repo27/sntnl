"""Left-rail collapsible sections + monitored-host selector contract pins."""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_LAYOUT_JS = _REPO / "static" / "sntnl" / "js" / "layout.js"
_SYSTEM_JS = _REPO / "static" / "sntnl" / "js" / "system.js"
_WIRE_JS = _REPO / "static" / "sntnl" / "js" / "wire.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_left_rail_sections_are_collapsible_with_persisted_state():
    html = _src(_HTML)
    for marker in (
        'aria-controls="system-vitals-body"',
        'id="system-vitals-body"',
        'aria-controls="directives-body"',
        'id="directives-body"',
        'aria-controls="documents-body"',
        'id="documents-body"',
    ):
        assert marker in html
    assert html.count('class="section-toggle"') == 3

    layout = _src(_LAYOUT_JS)
    assert "const RAIL_COLLAPSE_KEY = 'sntnl-rail-collapsed';" in layout
    assert "localStorage.setItem(RAIL_COLLAPSE_KEY, JSON.stringify([...collapsed]));" in layout
    # The title beside the chevron toggles too.
    assert "querySelector('h2')?.addEventListener('click', flip);" in layout

    css = _src(_CSS)
    assert ".section-toggle" in css
    assert '.section-toggle[aria-expanded="true"] .uplink-chevron' in css

    # Directives + vault-trail lists scroll in place like the uplinks lists.
    list_rule = css[css.index("#directives-list,") :]
    list_rule = list_rule[: list_rule.index("}") + 1]
    assert "#documents-list" in list_rule
    assert "overflow-y: auto" in list_rule
    assert "scrollbar-width: thin" in list_rule


def test_vitals_header_hosts_selector_replaces_local_node_tag():
    html = _src(_HTML)
    assert 'id="vitals-host-select"' in html
    assert "LOCAL.NODE" not in html

    system = _src(_SYSTEM_JS)
    # One source of truth: both selects funnel through setHost, which syncs
    # them, re-polls the card, and broadcasts to host-scoped surfaces.
    assert "function setHost(host)" in system
    assert "refs.vitalsHostSelect.value = next;" in system
    assert "document.dispatchEvent(new CustomEvent('sntnl-host-change', { detail: { host: next } }));" in system
    # The vitals card itself follows the selected host.
    assert "if (state.host === '4070') {" in system
    assert "normalizeRemotePayload" in system


def test_containers_and_ports_follow_the_selected_host():
    wire = _src(_WIRE_JS)

    assert "document.addEventListener('sntnl-host-change'" in wire
    assert "const hostParam = state.host === '4070' ? '?host=4070' : '';" in wire
    # Remote host is display-only: no stop/close/unlock controls.
    assert "if (pid && !port.identified && state.host !== '4070') {" in wire
    assert "if (state.host !== '4070' && rows.some((port) => !port.pid)) {" in wire
    # Per-host UI state resets on switch.
    assert "uplinkPanels.ports.identified.clear();" in wire
    assert "uplinkPanels.ports.open.clear();" in wire
