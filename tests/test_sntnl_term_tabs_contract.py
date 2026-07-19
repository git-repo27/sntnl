"""Terminal dock tabs + palette selector contract pins."""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_terminal_tabs_markup_and_palette_select_exist():
    html = _src(_HTML)

    assert 'id="term-tabs"' in html
    assert 'role="tablist" aria-label="Terminal sessions"' in html
    assert 'id="term-palette"' in html


def test_tab_cap_matches_server_session_cap():
    src = _src(_TERM_JS)
    server = (_REPO / "services" / "terminal" / "__init__.py").read_text(encoding="utf-8")

    assert "const MAX_TABS = 4;" in src
    assert "DEFAULT_MAX_SESSIONS = 4" in server
    assert "state.sessions.length >= MAX_TABS" in src
    # The server refuses a session past its cap with 1013 — the UI names it.
    assert "const capacity = event.code === 1013;" in src
    assert "setStatus(session, 'CAPACITY', 'is-error');" in src


def test_sessions_are_isolated_per_tab():
    src = _src(_TERM_JS)

    # Each tab owns its terminal, socket and reconnect state; frames route
    # through the owning session, never a shared module-level socket.
    assert "function createSession()" in src
    assert "function sendFrame(session, frame)" in src
    assert "session.socket.send(JSON.stringify(frame));" in src
    assert "function connectSocket(session)" in src
    assert "function scheduleReconnect(session)" in src
    assert "function destroySession(session)" in src
    assert "session.terminal?.dispose();" in src
    # Voice paste lands in the ACTIVE tab only.
    assert "const session = activeSession();" in src


def test_palette_set_matches_gnome_terminal_builtins_and_persists():
    src = _src(_TERM_JS)

    for palette_id in ("sntnl", "ubuntu", "gnome", "tango", "linux", "xterm",
                       "'solarized-dark'", "'solarized-light'"):
        assert palette_id in src
    assert "const PALETTE_KEY = 'sntnl-term-palette';" in src
    assert "window.localStorage.setItem(PALETTE_KEY, state.palette);" in src
    # Ubuntu's aubergine background — the marker that real palettes paint
    # their own ground instead of the transparent house theme.
    assert "'#300a24'" in src

    css = _src(_CSS)
    assert '.term-xterm[data-palette="sntnl"] .xterm-viewport' in css
    assert ".term-session-mount" in css
    assert ".term-tab-wrap" in css
