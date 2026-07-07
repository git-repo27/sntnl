"""Voice settings contract for classic Settings and STT stats."""
from pathlib import Path

from services.stt.stt_service import STTService
from src.settings import DEFAULT_SETTINGS

_REPO = Path(__file__).resolve().parent.parent
_INDEX_HTML = _REPO / "static" / "index.html"
_SETTINGS_JS = _REPO / "static" / "js" / "settings.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def _between(src: str, start: str, end: str) -> str:
    assert start in src
    assert end in src
    return src.split(start, 1)[1].split(end, 1)[0]


def test_voice_settings_defaults_are_part_of_the_server_contract():
    assert DEFAULT_SETTINGS["voice_hotkey"] == "Space"
    assert DEFAULT_SETTINGS["voice_hotkey_toggle"] is False
    assert DEFAULT_SETTINGS["voice_input_device"] == ""
    assert DEFAULT_SETTINGS["voice_input_device_label"] == ""


def test_stt_stats_passthrough_exposes_voice_contract_keys(monkeypatch):
    # Patch the REAL settings seam (src.settings.load_settings), not the
    # service's own _load_settings — a stub there once masked a whitelist bug
    # where saved voice_* prefs never reached the stats payload.
    service = STTService()
    monkeypatch.setattr(
        "src.settings.load_settings",
        lambda: {
            "stt_enabled": False,
            "stt_provider": "disabled",
            "voice_hotkey": "KeyV",
            "voice_hotkey_toggle": True,
            "voice_input_device": "mic-123",
            "voice_input_device_label": "Studio Mic",
        },
    )

    stats = service.get_stats()

    assert stats["voice_hotkey"] == "KeyV"
    assert stats["voice_hotkey_toggle"] is True
    assert stats["voice_input_device"] == "mic-123"
    assert "voice_input_device_label" not in stats


def test_voice_tab_html_contains_stt_block_and_voice_controls():
    src = _src(_INDEX_HTML)
    assert 'data-settings-tab="voice"' in src
    assert "<span>VOICE</span>" in src
    panel = _between(
        src,
        '<div data-settings-panel="voice" class="hidden">',
        "<!-- ═══ SEARCH TAB ═══ -->",
    )

    for element_id in [
        "set-sttProviderSelect",
        "set-sttModelSelect",
        "set-sttModelInput",
        "set-sttModelRow",
        "set-sttLangRow",
        "set-sttLangInput",
        "set-sttEnabledToggle",
        "set-sttConfigWrap",
        "set-sttSettingsMsg",
        "voice-input-device",
        "voice-hotkey",
        "voice-hotkey-toggle",
        "voice-mic-test-btn",
        "voice-mic-test-meter",
        "voice-mic-test-result",
    ]:
        assert f'id="{element_id}"' in panel

    assert '<select id="voice-input-device"' in panel
    assert '<input type="checkbox" id="voice-hotkey-toggle"' in panel


def test_voice_settings_js_populates_saves_and_renders_safely():
    src = _src(_SETTINGS_JS)
    block = _between(
        src,
        "/* ── Voice Settings ── */",
        "/* ── Speech to Text ── */",
    )

    assert "navigator.mediaDevices.enumerateDevices()" in block
    assert "audioinput" in block
    assert "voice_hotkey:" in block
    assert "voice_hotkey_toggle:" in block
    assert "voice_input_device:" in block
    assert "voice_input_device_label:" in block
    assert "fetch('/api/auth/settings'" in block
    assert "FormData()" in block
    assert "form.append('file'" in block
    assert "fetch('/api/stt/transcribe'" in block
    assert "createAnalyser()" in block
    assert ".textContent" in block
    assert ".innerHTML" not in block
