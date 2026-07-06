import hashlib
import io
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from services.stt import vad as vad_module


EXPECTED_SILERO_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"


def _wav_bytes(samples, sample_rate=16000):
    pcm = np.clip(np.asarray(samples) * 32767, -32768, 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


class EnergySession:
    def __init__(self):
        self.feeds = []

    def get_inputs(self):
        return [
            SimpleNamespace(name="input"),
            SimpleNamespace(name="state"),
            SimpleNamespace(name="sr"),
        ]

    def get_outputs(self):
        return [
            SimpleNamespace(name="output"),
            SimpleNamespace(name="stateN"),
        ]

    def run(self, _outputs, feed):
        self.feeds.append(feed)
        frame = feed["input"].reshape(-1)
        prob = 0.91 if float(np.max(np.abs(frame))) > 0.05 else 0.02
        return [
            np.array([[prob]], dtype=np.float32),
            feed["state"] + np.float32(1.0),
        ]


def _fake_vad(tmp_path):
    model_path = tmp_path / "silero.onnx"
    model_path.write_bytes(b"fake")
    session = EnergySession()
    return vad_module.SileroVAD(
        model_path=model_path,
        session_factory=lambda _path: session,
    ), session


def test_vad_frame_inference_uses_silero_stateful_contract(tmp_path):
    vad, session = _fake_vad(tmp_path)

    assert vad.is_speech(np.zeros(vad_module.FRAME_SIZE, dtype=np.float32)) == pytest.approx(0.02)
    assert vad.is_speech(np.ones(vad_module.FRAME_SIZE, dtype=np.float32) * 0.2) == pytest.approx(0.91)

    first_feed = session.feeds[0]
    second_feed = session.feeds[1]
    assert first_feed["input"].shape == (1, vad_module.FRAME_SIZE)
    assert first_feed["input"].dtype == np.float32
    assert first_feed["state"].shape == (2, 1, 128)
    assert first_feed["state"].dtype == np.float32
    assert first_feed["sr"].shape == ()
    assert int(first_feed["sr"]) == vad_module.SAMPLE_RATE
    assert np.all(second_feed["state"] == 1.0)


def test_vad_probe_pcm_distinguishes_silence_from_tone_with_stub(tmp_path):
    vad, _session = _fake_vad(tmp_path)
    t = np.arange(vad_module.SAMPLE_RATE // 5, dtype=np.float32) / vad_module.SAMPLE_RATE
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32) * 0.2

    silence = vad.probe_pcm(np.zeros_like(tone))
    burst = vad.probe_pcm(tone)

    assert silence.speech is False
    assert silence.prob == pytest.approx(0.02)
    assert burst.speech is True
    assert burst.prob == pytest.approx(0.91)


def test_vad_probe_audio_decodes_uploaded_wav_before_stub_inference(tmp_path):
    vad, _session = _fake_vad(tmp_path)
    t = np.arange(vad_module.SAMPLE_RATE // 5, dtype=np.float32) / vad_module.SAMPLE_RATE
    tone = np.sin(2 * np.pi * 220 * t).astype(np.float32) * 0.2

    result = vad.probe_audio(_wav_bytes(tone))

    assert result.speech is True
    assert result.prob == pytest.approx(0.91)


def test_endpoint_detector_waits_for_speech_then_hang_time():
    detector = vad_module.SpeechEndpointDetector(threshold=0.5, silent_probes_to_end=2)

    assert detector.update(0.1).ended is False
    heard = detector.update(0.8)
    first_silence = detector.update(0.2)
    second_silence = detector.update(0.1)

    assert heard.speech is True
    assert heard.silent_count == 0
    assert first_silence.speech is False
    assert first_silence.silent_count == 1
    assert first_silence.ended is False
    assert second_silence.silent_count == 2
    assert second_silence.ended is True


def test_vendored_vad_model_hash_and_source_note_are_recorded():
    model_path = vad_module.MODEL_PATH
    note_path = model_path.with_name("SOURCES.md")

    assert model_path.exists()
    assert hashlib.sha256(model_path.read_bytes()).hexdigest() == EXPECTED_SILERO_SHA256
    note = note_path.read_text(encoding="utf-8")
    assert EXPECTED_SILERO_SHA256 in note
    assert "snakers4/silero-vad" in note
    assert "v6.2.1" in note
    assert "MIT" in note


def test_real_silero_vad_scores_synthetic_silence_low():
    model_path = vad_module.MODEL_PATH
    if not model_path.exists():
        pytest.skip("vendored Silero VAD model is not present")

    vad = vad_module.SileroVAD(model_path=model_path)
    result = vad.probe_pcm(np.zeros(vad_module.SAMPLE_RATE, dtype=np.float32))

    assert result.speech is False
    assert result.prob < 0.1
