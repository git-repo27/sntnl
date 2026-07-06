"""Second Brain search UI (arc chunk B2) source-level contract.

The brain rail's search box must talk only to the B1 endpoint, render with
textContent (injection posture), debounce input, and restore the live trail
on Escape/empty via wire.js's own renderer — no parallel trail rendering.
"""
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_BRAIN_JS = _REPO / "static" / "sntnl" / "js" / "brainSearch.js"
_WIRE_JS = _REPO / "static" / "sntnl" / "js" / "wire.js"
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_brain_search_module_hits_only_the_brain_endpoint():
    src = _src(_BRAIN_JS)
    assert "const SEARCH_URL = '/api/sntnl/brain/search';" in src
    assert "credentials: 'same-origin'" in src
    assert src.count("fetch(") == 1
    assert "/api/chat" not in src


def test_brain_search_renders_text_content_only():
    src = _src(_BRAIN_JS)
    assert ".innerHTML" not in src
    assert ".textContent" in src


def test_brain_search_debounces_and_restores_trail():
    src = _src(_BRAIN_JS)
    assert "DEBOUNCE_MS" in src
    assert "renderVaultTrail" in src
    assert "import { renderVaultTrail } from './wire.js';" in src
    assert "'Escape'" in src


def test_wire_exports_the_trail_renderer():
    src = _src(_WIRE_JS)
    assert "export function renderVaultTrail()" in src


def test_html_wires_search_input_and_module():
    src = _src(_HTML)
    assert 'id="brain-search"' in src
    assert "brainSearch.js" in src
