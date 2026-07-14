"""Contracts for AI-driven UI commands and their real browser targets."""

import asyncio
import re
from pathlib import Path

from src.ai_interaction import (
    UI_CONTROL_PANELS,
    UI_CONTROL_TOGGLES,
    do_ui_control,
)


ROOT = Path(__file__).resolve().parents[1]
CHAT_STREAM = (ROOT / "static/js/chatStream.js").read_text(encoding="utf-8")
INDEX = (ROOT / "static/index.html").read_text(encoding="utf-8")
APP = (ROOT / "static/app.js").read_text(encoding="utf-8")
MEMORY = (ROOT / "static/js/memory.js").read_text(encoding="utf-8")
SESSIONS = (ROOT / "static/js/sessions.js").read_text(encoding="utf-8")
MODEL_PICKER = (ROOT / "static/js/modelPicker.js").read_text(encoding="utf-8")
GALLERY = (ROOT / "static/js/gallery.js").read_text(encoding="utf-8")
EMAIL = (ROOT / "static/js/emailLibrary.js").read_text(encoding="utf-8")
NOTES = (ROOT / "static/js/notes.js").read_text(encoding="utf-8")
SETTINGS = (ROOT / "static/js/settings.js").read_text(encoding="utf-8")
COOKBOOK = (ROOT / "static/js/cookbook.js").read_text(encoding="utf-8")


def _object_body(const_name: str) -> str:
    start = CHAT_STREAM.index(f"const {const_name} = Object.freeze({{")
    end = CHAT_STREAM.index("});", start)
    return CHAT_STREAM[start:end]


def _object_keys(const_name: str) -> set[str]:
    return set(re.findall(r"^  ([a-z_]+):", _object_body(const_name), re.MULTILINE))


def test_browser_implements_every_canonical_ui_name():
    assert _object_keys("UI_TOGGLE_CONTROLS") == set(UI_CONTROL_TOGGLES)
    assert _object_keys("UI_PANEL_OPENERS") == set(UI_CONTROL_PANELS)


def test_toggle_handlers_target_real_controls():
    toggle_contract = _object_body("UI_TOGGLE_CONTROLS")
    target_ids = re.findall(r"(?:checkboxId|buttonId): '([^']+)'", toggle_contract)

    assert target_ids
    for target_id in target_ids:
        assert f'id="{target_id}"' in INDEX, target_id

    assert "button.click()" in CHAT_STREAM
    assert "window._syncRagIndicator" not in toggle_contract


def test_panel_openers_use_real_click_apis_and_chat_tab():
    panel_contract = _object_body("UI_PANEL_OPENERS")

    assert "documents: () => sessionModule.openLibrary('documents')" in panel_contract
    assert "sessions: () => sessionModule.openLibrary('chats')" in panel_contract
    assert "skills: () => memoryModule.openPanel('skills')" in panel_contract
    assert "settings: () => import('./settings.js').then((mod) => mod.open())" in panel_contract
    assert "export function openLibrary(defaultTab)" in SESSIONS
    assert "export function openPanel(tab)" in MEMORY
    assert "export function openGallery()" in GALLERY
    assert "export function openEmailLibrary(opts = {})" in EMAIL
    assert "export function openPanel()" in NOTES
    assert "export function open(tab)" in SETTINGS
    assert "export async function open(opts)" in COOKBOOK
    assert "memoryModule.openPanel()" in APP
    assert 'data-memory-tab="skills"' in INDEX
    assert "skills-btn" not in CHAT_STREAM
    assert "open-settings-btn" not in CHAT_STREAM


def test_panel_aliases_emit_canonical_supported_targets():
    expected = {
        "history": "sessions",
        "chats": "sessions",
        "skills": "skills",
        "settings": "settings",
        "brain": "memories",
    }
    for alias, canonical in expected.items():
        result = asyncio.run(do_ui_control(f"open_panel {alias}"))
        assert result.get("ui_event") == "open_panel"
        assert result.get("panel") == canonical
        assert "error" not in result


def test_switch_model_syncs_real_picker_state():
    assert 'id="model-picker-label"' in INDEX
    assert "sessionModule.syncModelSelection(uiData.model, uiData.endpoint_url)" in CHAT_STREAM
    assert ".current-model-name" not in CHAT_STREAM
    assert "#current-model" not in CHAT_STREAM
    assert "export function syncModelSelection(modelId, url, endpointId)" in MODEL_PICKER
    # The real picker click path and the AI event share this state commit.
    assert MODEL_PICKER.count("syncModelSelection(m.mid, m.url, m.endpointId)") == 2
    assert "syncModelSelection," in SESSIONS


def test_unsupported_document_editor_toggle_fails_honestly():
    for name in ("document_editor", "documents", "docs"):
        result = asyncio.run(do_ui_control(f"toggle {name} off"))
        assert "ui_event" not in result
        assert "error" in result
        assert "no on/off UI control" in result["error"]

    toggles = asyncio.run(do_ui_control("get_toggles"))["results"]
    assert "document_editor" not in toggles
