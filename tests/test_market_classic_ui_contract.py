"""Classic Market tab contract pins."""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_INDEX = _REPO / "static" / "index.html"
_MARKET_JS = _REPO / "static" / "js" / "market.js"
_FEATURES_JS = _REPO / "static" / "js" / "features.js"
_ANSI_DOM_JS = _REPO / "static" / "js" / "ansiDom.js"
_HUD_ANSI_DOM_JS = _REPO / "static" / "sntnl" / "js" / "ansiDom.js"
_HUD_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_market_rail_button_modal_and_module_are_wired():
    html = _src(_INDEX)

    assert 'id="rail-market"' in html
    assert 'id="market-modal"' in html
    assert 'id="close-market-modal"' in html
    assert 'id="market-chart-view-canvas"' in html
    assert 'id="market-chart-view-terminal"' in html
    assert 'id="market-terminal-chart"' in html
    assert 'src="/static/js/market.js"' in html


def test_market_module_fetches_symbol_override_quotes():
    src = _src(_MARKET_JS)

    assert "const MARKET_QUOTES_URL = '/api/market/quotes';" in src
    assert "return `${MARKET_QUOTES_URL}?symbols=${encodeURIComponent(symbols.join(','))}`;" in src
    assert "fetch(quotesUrlForSymbols(AT_A_GLANCE_SYMBOLS)" in src


def test_market_briefing_posts_run_and_renders_markdown_safely():
    src = _src(_MARKET_JS)

    assert "const BRIEF_RUN_URL = '/api/briefing/run';" in src
    assert "fetch(BRIEF_RUN_URL" in src
    assert "method: 'POST'" in src
    assert "export async function runBriefing()" in src
    assert "renderSafeMarkdown(refs.briefBody, data.markdown || '')" in src
    assert "markdownModule.processWithThinking(markdownModule.squashOutsideCode(markdown || ''))" in src
    assert ".innerHTML = markdown" not in src


def test_market_canvas_direction_coloring_is_pinned_in_bar_loop():
    src = _src(_MARKET_JS)

    assert "const MARKET_CANDLE_UP_COLOR = cssVar('--green', '#50fa7b');" in src
    assert "const MARKET_CANDLE_DOWN_COLOR = cssVar('--red', '#e06c75');" in src
    assert "ctx.strokeStyle = bar.c >= bar.o ? MARKET_CANDLE_UP_COLOR : MARKET_CANDLE_DOWN_COLOR;" in src
    assert "ctx.fillStyle = ctx.strokeStyle;" in src


def test_market_terminal_toggle_fetches_colored_terminal_chart_safely():
    src = _src(_MARKET_JS)

    assert "import { renderAnsiToDom } from './ansiDom.js';" in src
    assert "const MARKET_TERMINAL_CHART_WIDTH = 120;" in src
    assert "export function setMarketChartView(view)" in src
    assert "loadTerminalChart(state.selectedSymbol)" in src
    assert "terminal?range=6mo&interval=1d&width=${MARKET_TERMINAL_CHART_WIDTH}" in src
    assert "&color=true" in src
    assert "renderAnsiToDom(refs.marketTerminalChart, text);" in src
    assert "refs.marketTerminalChart.textContent = err.message || 'Failed to load terminal chart';" in src


def test_ansi_dom_converter_builds_classed_text_nodes_without_innerhtml():
    classic = _src(_ANSI_DOM_JS)
    hud = _src(_HUD_ANSI_DOM_JS)

    for src in (classic, hud):
        assert "export function renderAnsiToDom(container, value)" in src
        assert "document.createElement('span')" in src
        assert ".textContent = text" in src
        assert "container.replaceChildren(fragment)" in src
        assert "'38;2;0;210;85': 'ansi-green'" in src
        assert "'38;2;215;55;55': 'ansi-red'" in src
        assert "'48;2;36;40;36': 'ansi-bg-dark'" in src
        assert "ansi-dim" in src
        assert "innerHTML" not in src


def test_hud_market_fetches_colored_terminal_chart_through_converter():
    src = _src(_HUD_TERM_JS)

    assert "import { renderAnsiToDom } from './ansiDom.js';" in src
    assert "color=true" in src
    assert "renderAnsiToDom(refs.marketChart, text);" in src


def test_features_hub_markup_and_script_are_wired():
    html = _src(_INDEX)

    assert 'id="rail-features"' in html
    assert 'id="features-modal"' in html
    assert 'id="close-features-modal"' in html
    assert 'data-feature-action="market"' in html
    assert 'data-feature-action="brief"' in html
    assert 'data-feature-action="cookbook"' in html
    assert 'data-feature-action="voice-settings"' in html
    assert 'data-feature-action="hud"' in html
    assert 'data-feature-action="terminal-charts"' in html
    assert 'src="/static/js/features.js"' in html


def test_features_hub_reuses_existing_module_actions():
    src = _src(_FEATURES_JS)

    assert "import { openMarket, runBriefing, setMarketChartView } from './market.js';" in src
    assert "import cookbookModule from './cookbook.js';" in src
    assert "import settingsModule from './settings.js';" in src
    assert "openMarket();" in src
    assert "runBriefing();" in src
    assert "cookbookModule.open();" in src
    assert "settingsModule.open('voice');" in src
    assert "setMarketChartView('terminal');" in src
    assert "window.location.assign('/')" in src
    assert "fetch(" not in src
    assert "/api/briefing/run" not in src


def test_new_features_have_tools_sidebar_entries():
    html = (_REPO / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="tool-market-btn"' in html
    assert 'id="tool-features-btn"' in html
    market_js = (_REPO / "static" / "js" / "market.js").read_text(encoding="utf-8")
    assert "document.getElementById('tool-market-btn')?.addEventListener('click', openMarket);" in market_js
    features_js = (_REPO / "static" / "js" / "features.js").read_text(encoding="utf-8")
    assert "document.getElementById('tool-features-btn')?.addEventListener('click', toggleFeatures);" in features_js
