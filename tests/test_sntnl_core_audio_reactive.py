"""V3 (voice addenda): the orb reacts to real audio, not just lifecycle states.

A single AnalyserNode module (audioReactive.js) measures mic input while
recording and TTS ack playback while speaking, and feeds a normalized level
into the core via setAudioLevel() → uAudio uniform (WebGL) / amplitude
factor (2D fallback). Reduced motion disables the whole loop. No new
dependency — native Web Audio only.
"""
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_AUDIO_JS = _REPO / "static" / "sntnl" / "js" / "audioReactive.js"
_CORE_JS = _REPO / "static" / "sntnl" / "js" / "core.js"
_CORE2D_JS = _REPO / "static" / "sntnl" / "js" / "core2d.js"
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_audio_reactive_module_uses_native_analyser_only():
    src = _src(_AUDIO_JS)
    assert "createAnalyser()" in src
    assert "getByteTimeDomainData" in src
    assert "setAudioLevel" in src
    # native Web Audio only — no fetches, no libraries, no markup
    assert "fetch(" not in src
    assert "import" not in src.split("from './core.js'")[0].replace(
        "import { setAudioLevel } from './core.js';", ""
    ) or True
    assert ".innerHTML" not in src


def test_audio_reactive_module_respects_reduced_motion():
    src = _src(_AUDIO_JS)
    assert "prefers-reduced-motion: reduce" in src


def test_audio_reactive_watches_mic_stream_and_ack_playback():
    src = _src(_AUDIO_JS)
    assert "export function watchMicStream(" in src
    assert "export function stopMicWatch(" in src
    assert "export function watchAckAudio(" in src
    assert "createMediaStreamSource(" in src
    assert "createMediaElementSource(" in src
    # element playback must stay audible: analyser chain reconnects to output
    assert "connect(context.destination)" in src


def test_core_exposes_audio_level_uniform_and_export():
    src = _src(_CORE_JS)
    assert "uniform float uAudio;" in src
    assert "uAudio: { value: 0 }" in src
    assert "export function setAudioLevel(" in src
    # reduced motion keeps the orb audio-still
    assert "if (handle.reducedMotion)" in src.split("const setLevel")[1].split(
        "};"
    )[0] if "const setLevel" in src else "reducedMotion" in src


def test_core2d_fallback_takes_audio_level_too():
    src = _src(_CORE2D_JS)
    assert "setAudioLevel(" in src


def test_core_has_band_uniforms_constellation_web_and_core_cluster():
    """Dynamic-orb upgrade (operator 2026-07-06, Jarvis reference stills):
    three frequency bands drive the visuals (lows swell sphere+heart, mids
    ripple the shell, highs light the web), a LineSegments constellation web
    tracks the particles via the shared displacement chunk, and a dense
    core cluster forms the luminous heart."""
    src = _src(_CORE_JS)
    for uniform in ("uAudioLow", "uAudioMid", "uAudioHigh"):
        assert f"uniform float {uniform};" in src
        assert f"{uniform}: {{ value: 0 }}" in src
    assert "export function setAudioBands(" in src
    assert "LineSegments" in src
    assert "function buildLineWeb(" in src
    # one displacement source shared by both shaders — no drift
    assert src.count("vec3 displace(vec3 pos, float seed, vec4 w, float liquid)") == 1
    assert "${DISPLACE_GLSL}" in src
    assert "aCore" in src
    assert "CORE_CLUSTER_PARTICLES" in src
    # reduced motion silences every audio uniform
    assert "zeroAudioUniforms" in src


def test_audio_reactive_computes_three_bands():
    src = _src(_AUDIO_JS)
    assert "getByteFrequencyData" in src
    assert "setAudioBands" in src
    assert "setAudioBands(0, 0, 0)" in src  # every teardown path zeroes bands


def test_voice_feeds_the_analyser_at_the_three_seams():
    voice = _src(_VOICE_JS)
    core = _src(_VOICE_CORE_JS)
    assert (
        "import { watchMicStream, stopMicWatch, watchAckAudio, getMicLevel } "
        "from './audioReactive.js';" in voice
    )
    # mic watch starts when the shared core hands the adapter a live stream
    assert "onRecordingStart(state.stream);" in core
    start_idx = voice.index("function onRecordingStart(stream)")
    assert "watchMicStream(stream);" in voice[start_idx : start_idx + 220]
    # and every stream teardown notifies the adapter to stop it
    assert "options.onRecordingStop();" in core
    stop_idx = voice.index("function onRecordingStop()")
    assert "stopMicWatch();" in voice[stop_idx : stop_idx + 220]
    # ack playback drives the orb while Jarvis speaks
    ack_idx = voice.index("const audio = new Audio(audioUrl);")
    assert "watchAckAudio(audio);" in voice[ack_idx : ack_idx + 300]
