"""SNTNL HUD voice settings stay wired to the fixed settings contract."""
import re
from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_SETTINGS_JS = _REPO / "static" / "sntnl" / "js" / "voiceSettings.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_voice_settings_buttons_exist_in_audio_and_code_panels():
    html = _src(_HTML)
    audio_header = html[html.index('<section id="audio-panel"') : html.index('<div id="audio-waveform"')]
    code_topbar = html[html.index('<header class="code-topbar"') : html.index('<div class="code-main">')]

    assert '<button id="audio-voice-settings" class="hud-mini-button" type="button">VOICE</button>' in audio_header
    assert '<button id="code-voice-settings" class="hud-mini-button" type="button">VOICE</button>' in code_topbar
    assert '<script type="module" src="/static/sntnl/js/voiceSettings.js"></script>' in html


def test_voice_settings_module_renders_controls_and_stays_text_content_only():
    src = _src(_VOICE_SETTINGS_JS)

    for literal in (
        "voice-settings-dialog",
        "voice-settings-device",
        "voice-settings-hotkey",
        "voice-settings-toggle",
        "voice-settings-test",
        "voice-settings-level",
        "voice-settings-result",
    ):
        assert literal in src
    assert "dialog.hidden = true" in src
    assert "role', 'dialog'" in src
    assert ".textContent" in src
    assert ".innerHTML" not in src


def test_voice_settings_loads_stats_saves_changed_settings_and_applies_live_prefs():
    src = _src(_VOICE_SETTINGS_JS)

    assert "const STATS_URL = '/api/stt/stats';" in src
    assert "const SETTINGS_URL = '/api/auth/settings';" in src
    assert "fetch(STATS_URL, { credentials: 'same-origin' })" in src
    assert "voice_hotkey" in src
    assert "voice_hotkey_toggle" in src
    assert "voice_input_device" in src
    assert "voice_input_device_label" in src
    assert "fetch(SETTINGS_URL, {" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert "headers: { 'Content-Type': 'application/json' }" in src
    assert "body: JSON.stringify(changes)" in src
    assert "applyVoicePrefs({ hotkey: state.hotkey, toggle: state.toggle, deviceId: state.deviceId });" in src


def test_voice_settings_enumerates_devices_captures_hotkey_and_runs_real_mic_test():
    src = _src(_VOICE_SETTINGS_JS)

    assert "enumerateDevices()" in src
    assert "device.kind === 'audioinput'" in src
    assert "SYSTEM DEFAULT" in src
    assert "PRESS A KEY" in src
    assert "event.code === 'Escape'" in src
    assert "createAnalyser()" in src
    assert "getByteTimeDomainData" in src
    assert "MediaRecorder(stream)" in src
    assert "window.setTimeout(resolve, MIC_TEST_MS)" in src
    assert "form.append('file', blob, 'voice-test.webm');" in src
    assert "fetch(TRANSCRIBE_URL" in src
    assert "track.stop()" in src


def test_voice_settings_buttons_call_voice_settings_open():
    src = _src(_VOICE_SETTINGS_JS)

    assert "const voiceSettings = { open, close };" in src
    assert "window.voiceSettings = voiceSettings;" in src
    assert "button.addEventListener('click', () => voiceSettings.open());" in src
    assert "document.getElementById('audio-voice-settings')" in src
    assert "document.getElementById('code-voice-settings')" in src
    assert "event.code === 'Escape'" in src
    assert "close();" in src


def test_voice_js_exports_applies_defaults_and_consumes_stats_prefs():
    voice = _src(_VOICE_JS)
    core = _src(_VOICE_CORE_JS)

    assert "const DEFAULT_VOICE_HOTKEY = 'Space';" in core
    assert "const voicePrefs = {" in core
    assert "hotkey: DEFAULT_VOICE_HOTKEY" in core
    assert "toggle: false" in core
    assert "deviceId: ''" in core
    assert "export function applyVoicePrefs({ hotkey, toggle, deviceId } = {})" in voice
    assert "voiceCore?.applyVoicePrefs({ hotkey, toggle, deviceId });" in voice
    assert "voicePrefs.hotkey = normalizedHotkey || DEFAULT_VOICE_HOTKEY;" in core
    assert "voicePrefs.toggle = Boolean(toggle);" in core
    assert "voicePrefs.deviceId = String(deviceId || '');" in core
    assert "applyVoicePrefs({" in core[core.index("const stats = response.ok ? await response.json() : {};") :]
    assert "hotkey: stats.voice_hotkey" in core
    assert "toggle: stats.voice_hotkey_toggle" in core
    assert "deviceId: stats.voice_input_device" in core


def test_voice_js_uses_configured_hotkey_without_changing_default_hold_and_tap_flow():
    src = _src(_VOICE_CORE_JS)
    keydown = src[src.index("function onKeyDown(event)") : src.index("function onKeyUp(event)")]
    keyup = src[src.index("function onKeyUp(event)") : src.index("function applyVoicePrefs(prefs = {})")]

    assert "function isConfiguredVoiceHotkey(event)" in src
    assert "event.code === voicePrefs.hotkey" in src
    assert "event.code === 'Space'" not in keydown
    assert "event.code !== 'Space'" not in keydown
    assert "event.code === 'Space'" not in keyup
    assert "event.code !== 'Space'" not in keyup
    assert "if (!isConfiguredVoiceHotkey(event) || event.repeat) return;" in keydown
    assert "if (!isConfiguredVoiceHotkey(event)) return;" in keyup
    assert "if (voicePrefs.toggle) return;" in keyup
    assert re.search(r"state\.spaceHeld = true;\s+startRecording\(\);", keydown)
    assert "if (pressMs <= TAP_TOGGLE_MAX_MS)" in keyup
    assert "activateTapMode();" in keyup
    assert "stopRecording(false);" in keyup


def test_voice_js_toggle_mode_uses_existing_tap_listening_and_stops_on_second_press():
    src = _src(_VOICE_CORE_JS)
    keydown = src[src.index("function onKeyDown(event)") : src.index("function onKeyUp(event)")]

    assert "if (voicePrefs.toggle) {" in keydown
    assert "state.pendingTapMode = true;" in keydown
    assert "startRecording();" in keydown
    assert "if (state.recorder) {" in keydown
    assert "stopRecording(false);" in keydown
    assert "activateTapMode();" in src
    hold_match = re.search(r"state\.spaceHeld = true;\s+startRecording\(\);", keydown)
    assert hold_match
    assert keydown.index("if (voicePrefs.toggle) {") < hold_match.start()


def test_voice_js_uses_configured_device_with_exact_constraint_and_default_retry():
    src = _src(_VOICE_CORE_JS)

    assert "function voiceAudioConstraints()" in src
    assert "deviceId: { exact: voicePrefs.deviceId }" in src
    assert "async function getVoiceMediaStream()" in src
    assert "navigator.mediaDevices.getUserMedia(voiceAudioConstraints())" in src
    assert "navigator.mediaDevices.getUserMedia({ audio: true })" in src
    assert re.search(
        r"try \{\s+return await navigator\.mediaDevices\.getUserMedia\(voiceAudioConstraints\(\)\);"
        r"\s+\} catch \(error\) \{\s+if \(!voicePrefs\.deviceId\) throw error;"
        r"\s+return navigator\.mediaDevices\.getUserMedia\(\{ audio: true \}\);",
        src,
    )
    assert "state.stream = await getVoiceMediaStream();" in src
