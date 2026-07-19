"""HUD Market Brief surface contract pins."""

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_VITALS_JS = _REPO / "static" / "sntnl" / "js" / "vitals.js"
_SYSTEM_JS = _REPO / "static" / "sntnl" / "js" / "system.js"
_BRIEF_JS = _REPO / "static" / "sntnl" / "js" / "brief.js"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_hud_markup_wires_market_brief_card_and_dock():
    html = _src(_HTML)

    assert re.search(r"<button[^>]+id=\"vital-market\"", html)
    for marker in (
        'id="brief-card-age"',
        'id="brief-card-state"',
        'id="brief-card-counts"',
        'id="brief-card-refresh"',
        'id="brief-dock"',
        'id="brief-dock-panel"',
        'id="brief-dock-close"',
        'id="brief-dock-created"',
        'id="brief-dock-watchlist"',
        'id="brief-dock-body"',
        'src="/static/sntnl/js/brief.js"',
    ):
        assert marker in html


def test_terminal_market_pane_markup_exists():
    html = _src(_HTML)

    assert 'id="term-view-market"' in html
    assert 'aria-controls="term-market"' in html
    assert 'id="term-market"' in html
    assert 'id="term-market-symbols"' in html
    assert 'id="term-market-chart"' in html


def test_vitals_js_no_longer_polls_market_quotes():
    src = _src(_VITALS_JS)
    system_src = _src(_SYSTEM_JS)

    assert "card('vital-system')" not in src
    assert "document.getElementById('vital-system')" in system_src
    assert "card('vital-market')" not in src
    assert "/api/market/quotes" not in src
    assert "marketSpark" not in src
    assert "pollMarket" not in src


def test_brief_module_posts_runs_polls_active_status_and_fetches_watchlist():
    src = _src(_BRIEF_JS)

    assert "const BRIEF_RUN_URL = '/api/briefing/run';" in src
    assert "const BRIEF_STATUS_URL = '/api/briefing/status';" in src
    assert "const BRIEF_LATEST_URL = '/api/briefing/latest';" in src
    assert "const WATCHLIST_URL = '/api/market/watchlist';" in src
    assert "const MARKET_QUOTES_URL = '/api/market/quotes';" in src
    assert "fetch(BRIEF_RUN_URL, { method: 'POST', credentials: 'same-origin' })" in src
    assert "fetch(BRIEF_STATUS_URL" in src
    assert "isRunningState(data?.state)" in src
    assert "state.statusTimer = window.setTimeout(pollBriefingStatus, STATUS_POLL_MS);" in src
    assert "stopStatusPolling();" in src
    assert "fetch(WATCHLIST_URL" in src
    assert "fetch(quotesUrlForSymbols" in src


def test_brief_module_renders_untrusted_markdown_without_raw_html():
    src = _src(_BRIEF_JS)

    assert "function renderBriefMarkdown(container, markdown)" in src
    assert ".innerHTML" not in src
    # Inline **bold**/_em_ handling builds DOM nodes — never HTML strings.
    assert "function appendInlineText(node, text)" in src
    assert "document.createTextNode(part)" in src
    assert "strong.textContent = part.slice(2, -2);" in src
    assert ".textContent = markdown" not in src
    assert "window.sntnlBriefDock" in src
    assert "open: openBriefDock" in src
    assert "close: closeBriefDock" in src
    assert "isOpen: () => isBriefDockOpen()" in src
    assert "refresh: refreshBrief" in src
    assert "window.sntnlMarketPane?.show?.(symbol)" in src


def test_term_js_market_view_colored_chart_and_timer_contract():
    src = _src(_TERM_JS)

    assert "import { renderAnsiToDom } from './ansiDom.js';" in src
    assert "marketButton: document.getElementById('term-view-market')" in src
    assert "marketPane: document.getElementById('term-market')" in src
    assert "marketChart: document.getElementById('term-market-chart')" in src
    assert "state.view = view === 'market' ? 'market' : view === 'terminal' ? 'terminal' : 'readout';" in src
    assert "refs.marketPane.hidden = state.view !== 'market';" in src
    assert "refs.marketButton?.classList.toggle('is-active', state.view === 'market');" in src
    assert "window.clearInterval(state.marketRefreshTimer);" in src
    assert "fetch(chartUrlForSymbol(state.marketSymbol)" in src
    assert "color=true" in src
    assert "renderAnsiToDom(refs.marketChart, text);" in src
    assert "window.sntnlMarketPane = { show: showMarketPane };" in src


def test_term_dock_is_resizable_with_persisted_height():
    html = _src(_HTML)
    assert 'id="term-dock-resize"' in html

    src = _src(_TERM_JS)
    assert "const DOCK_HEIGHT_KEY = 'sntnl-term-dock-height';" in src
    assert "dock.style.setProperty('--term-dock-height'" in src
    assert "window.localStorage.setItem(DOCK_HEIGHT_KEY" in src
    # xterm refits (active tab) and the market chart refetches at the new grid
    assert "activeSession()?.fit?.fit();" in src
    assert "if (state.view === 'market') loadMarketChart();" in src
    assert "function marketChartGrid()" in src
    assert "width=${grid.width}&height=${grid.height}" in src

    css = (_REPO / "static" / "sntnl" / "sntnl.css").read_text(encoding="utf-8")
    assert "var(--term-dock-height, clamp(196px, 34vh, 360px))" in css


def test_term_dock_collapse_minimizes_and_end_kills_session():
    # Operator 2026-07-07: collapsing the dock must NOT end the shell —
    # only the explicit END control closes the socket.
    html = _src(_HTML)
    assert 'id="term-session-end"' in html

    src = _src(_TERM_JS)
    toggle_idx = src.index("refs.toggle.addEventListener('click'")
    end_idx = src.index("refs.sessionEnd?.addEventListener('click'")
    toggle_block = src[toggle_idx:end_idx]
    assert "closeSocket(" not in toggle_block
    end_block = src[end_idx:end_idx + 300]
    assert "closeSocket(session);" in end_block
