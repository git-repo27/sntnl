"""Classic Market tab contract pins."""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_INDEX = _REPO / "static" / "index.html"
_MARKET_JS = _REPO / "static" / "js" / "market.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_market_rail_button_modal_and_module_are_wired():
    html = _src(_INDEX)

    assert 'id="rail-market"' in html
    assert 'id="market-modal"' in html
    assert 'id="close-market-modal"' in html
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
    assert "renderSafeMarkdown(refs.briefBody, data.markdown || '')" in src
    assert "markdownModule.processWithThinking(markdownModule.squashOutsideCode(markdown || ''))" in src
    assert ".innerHTML = markdown" not in src
