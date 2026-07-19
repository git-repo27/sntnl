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
    assert "fetch(`/api/host/containers${hostParam}`" in src
    assert "fetch(`/api/host/ports${hostParam}`" in src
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
    assert "title.textContent = `:${portNumber}`;" in src


def test_port_rows_name_system_owners_and_close_only_visible_pids():
    src = _src(_WIRE_JS)

    # Root/system-owned sockets are labelled honestly (with a service hint
    # when known) and get NO close button — the app cannot kill them.
    assert "status.textContent = hint ? `SYSTEM ${DOT} ${hint}` : 'SYSTEM';" in src
    # Hover reveals the untruncated row (+ command line when known).
    assert "const fullLabel = `:${portNumber} ${DOT} ${status.textContent}`;" in src
    assert "row.title = port?.cmd ? `${fullLabel}\\n${String(port.cmd)}` : fullLabel;" in src
    # A port appearing after an identify scan is flagged as new.
    assert "? `NEW PORTS ${DOT} UNLOCK TO IDENTIFY`" in src
    # Close is offered only when the owning pid is visible, behind the same
    # two-tap CONFIRM arm the container stop uses, cleared on collapse.
    assert "if (pid) {" in src
    assert "fetch(`/api/host/ports/${encodeURIComponent(portNumber)}/close`, {" in src
    assert "status.textContent = 'CLOSING\\u2026';" in src
    assert "window.setTimeout(() => disarmPortClose(row, button, key), 3000);" in src
    assert "function clearPortArms()" in src
    assert "clearPortArms();" in src


def test_port_rows_expand_to_detail_block_on_click():
    src = _src(_WIRE_JS)

    assert "function renderPortDetail(port, pid, hint)" in src
    assert "main.className = 'uplink-host-main uplink-port-toggle';" in src
    assert "main.setAttribute('aria-expanded', opening ? 'true' : 'false');" in src
    # Expansion state survives the 20s poll re-render via the panel key set.
    assert "uplinkPanels.ports.open.add(detailKey);" in src
    assert "uplinkPanels.ports.open.delete(detailKey);" in src

    css = _src(_CSS)
    assert ".uplink-port-detail" in css
    assert ".uplink-port-toggle" in css
    assert ".uplink-detail-value.is-danger" in css


def test_uplink_host_rows_reserve_columns_for_badge_and_button():
    css = _src(_CSS)
    row_rule = css[css.index(".uplink-host-row {") :]
    row_rule = row_rule[: row_rule.index("}") + 1]

    assert "grid-template-columns: minmax(0, 1fr) auto auto;" in row_rule


def test_ports_unlock_flow_never_stores_the_password():
    src = _src(_WIRE_JS)

    # Password is read once from the field, the field is cleared immediately,
    # and the value goes only into the one identify POST — no storage seams.
    assert "const password = input.value;" in src
    assert "input.value = '';" in src
    assert "fetch('/api/host/ports/identify', {" in src
    assert "body: JSON.stringify({ password })" in src
    assert "input.type = 'password';" in src
    assert "input.autocomplete = 'off';" in src
    assert "localStorage" not in src.split("function identifyPorts")[1].split("function renderPortsUnlockRow")[0]
    # Identified system owners and remote hosts are display-only — no close.
    assert "if (pid && !port.identified && state.host !== '4070') {" in src
    assert "statusEl.textContent = 'WRONG PASSWORD';" in src
    assert "statusEl.textContent = 'TOO MANY TRIES · WAIT A MINUTE';" in src


def test_uplink_subsection_bodies_scroll_in_place():
    css = _src(_CSS)
    body_rule = css[css.index("/* Containers/ports lists scroll in place") :]
    body_rule = body_rule[: body_rule.index("}") + 1]

    assert "max-height" in body_rule
    assert "overflow-y: auto" in body_rule
    assert "scrollbar-width: thin" in body_rule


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
