"""Dictate-into-surface + VU meter + local silence detection (operator
2026-07-07): Ctrl+hotkey records everywhere and routes the raw transcript
into the focused surface (CODE editor / terminal); the Audio I/O bar shows
live decibel dynamics; tap-mode silence detection runs on the local
analyser instead of server VAD probes that choked on headerless chunks."""
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_AUDIO_JS = _REPO / "static" / "sntnl" / "js" / "audioReactive.js"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"
_CODE_JS = _REPO / "static" / "sntnl" / "js" / "code.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path} must exist"
    return path.read_text(encoding="utf-8")


def test_ctrl_hotkey_dictates_into_focused_surface():
    src = _src(_VOICE_JS)
    ctrl_idx = src.index("if (event.ctrlKey && isConfiguredVoiceHotkey(event)")
    typable_idx = src.index("if (keyTargetIsTypable(event.target)) return;")
    # the combo branch must run BEFORE the typable lockout
    assert ctrl_idx < typable_idx
    assert "function resolveDictationTarget(target)" in src
    assert "function deliverDictation(target, transcript)" in src
    # raw transcript takes priority over command matching
    capture_idx = src.index("if (state.captureTarget) {")
    command_idx = src.index("const voiceCommand = matchVoiceCommand(transcript);")
    assert capture_idx < command_idx
    # plain-hotkey paths clear a stale target
    assert src.count("state.captureTarget = null;") >= 3


def test_surface_seams_exist_and_are_safe():
    term = _src(_TERM_JS)
    assert "paste: (text) =>" in term
    # no newline may reach the shell — nothing auto-executes
    assert "replace(/[\\r\\n]+/g, ' ')" in term
    code = _src(_CODE_JS)
    assert "window.sntnlCode" in code
    assert "insertDictation" in code
    assert "replaceSelection" in code


def test_waveform_vu_dynamics():
    audio = _src(_AUDIO_JS)
    assert "setWaveformLevel" in audio
    assert "'--vu'" in audio or '"--vu"' in audio
    css = _src(_CSS)
    assert "var(--vu, 0)" in css


def test_tap_silence_uses_local_analyser_first():
    voice = _src(_VOICE_JS)
    assert "getMicLevel" in voice
    assert "VAD_LEVEL_THRESHOLD" in voice
    # server probe remains only as fallback
    assert "probeVadChunk" in voice
    audio = _src(_AUDIO_JS)
    assert "export function getMicLevel()" in audio
