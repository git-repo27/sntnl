"""Dictate-into-surface + VU meter + local silence detection (operator
2026-07-07): Ctrl+hotkey records everywhere and routes the raw transcript
into the focused surface (CODE editor / terminal); the Audio I/O bar shows
live decibel dynamics; tap-mode silence detection runs on the local
analyser instead of server VAD probes that choked on headerless chunks."""
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_AUDIO_JS = _REPO / "static" / "sntnl" / "js" / "audioReactive.js"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"
_CODE_JS = _REPO / "static" / "sntnl" / "js" / "code.js"
_CSS = _REPO / "static" / "sntnl" / "sntnl.css"


def _src(path: Path) -> str:
    assert path.exists(), f"{path} must exist"
    return path.read_text(encoding="utf-8")


def test_ctrl_hotkey_dictates_into_focused_surface():
    core = _src(_VOICE_CORE_JS)
    voice = _src(_VOICE_JS)
    ctrl_idx = core.index("if (event.ctrlKey && isConfiguredVoiceHotkey(event)")
    typable_idx = core.index("if (options.keyTargetIsTypable(event.target)) return;")
    # the combo branch must run BEFORE the typable lockout
    assert ctrl_idx < typable_idx
    assert "function resolveHudDictationTarget(target)" in voice
    assert "export function deliverDictation(target, transcript" in core
    # raw transcript takes priority over command matching
    capture_idx = core.index("if (state.captureTarget) {")
    command_idx = core.index("const voiceCommand = options.matchCommand(transcript);")
    assert capture_idx < command_idx
    # plain-hotkey paths clear a stale target
    assert core.count("state.captureTarget = null;") >= 3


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
    core = _src(_VOICE_CORE_JS)
    assert "getMicLevel" in voice
    assert "VAD_LEVEL_THRESHOLD" in core
    # server probe remains only as fallback
    assert "probeVadChunk" in core
    audio = _src(_AUDIO_JS)
    assert "export function getMicLevel()" in audio
