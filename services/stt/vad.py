"""Local Silero VAD ONNX wrapper for short STT audio probes."""

from __future__ import annotations

import io
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SIZE = 512
DEFAULT_THRESHOLD = 0.5
DEFAULT_SILENT_PROBES_TO_END = 3
MODEL_PATH = Path(__file__).resolve().parent / "models" / "silero_vad_v6.2.1.onnx"


class VADUnavailable(RuntimeError):
    """Raised when the local VAD model or runtime cannot be used."""


@dataclass(frozen=True)
class VADProbeResult:
    speech: bool
    prob: float


@dataclass(frozen=True)
class EndpointState:
    speech: bool
    prob: float
    silent_count: int
    ended: bool


class SpeechEndpointDetector:
    """Threshold + hang-time helper for detecting speech end from probe scores."""

    def __init__(
        self,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        silent_probes_to_end: int = DEFAULT_SILENT_PROBES_TO_END,
    ):
        self.threshold = float(threshold)
        self.silent_probes_to_end = int(silent_probes_to_end)
        self.heard_speech = False
        self.silent_count = 0

    def reset(self) -> None:
        self.heard_speech = False
        self.silent_count = 0

    def update(self, prob: float) -> EndpointState:
        score = float(prob)
        speech = score >= self.threshold
        if speech:
            self.heard_speech = True
            self.silent_count = 0
        elif self.heard_speech:
            self.silent_count += 1
        else:
            self.silent_count = 0
        ended = self.heard_speech and self.silent_count >= self.silent_probes_to_end
        return EndpointState(
            speech=speech,
            prob=score,
            silent_count=self.silent_count,
            ended=ended,
        )

    def accept_frame(self, vad: "SileroVAD", frame: np.ndarray) -> EndpointState:
        return self.update(vad.is_speech(frame))


class SileroVAD:
    """Thin stateful ONNXRuntime session for Silero VAD v6 ONNX."""

    def __init__(
        self,
        *,
        model_path: Path = MODEL_PATH,
        threshold: float = DEFAULT_THRESHOLD,
        session_factory: Callable[[Path], object] | None = None,
    ):
        self.model_path = Path(model_path)
        self.threshold = float(threshold)
        self._session_factory = session_factory
        self._session = None
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._lock = threading.RLock()
        self._unavailable_reason: str | None = None

    @property
    def unavailable_reason(self) -> str | None:
        self.available
        return self._unavailable_reason

    @property
    def available(self) -> bool:
        if not self.model_path.exists():
            self._unavailable_reason = f"VAD model missing: {self.model_path}"
            return False
        if self._session_factory is None:
            try:
                import onnxruntime  # noqa: F401
            except Exception as exc:
                self._unavailable_reason = f"onnxruntime unavailable: {exc}"
                return False
        self._unavailable_reason = None
        return True

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def is_speech(self, frame: np.ndarray) -> float:
        arr = np.asarray(frame, dtype=np.float32).reshape(-1)
        if arr.size != FRAME_SIZE:
            raise ValueError(f"Silero VAD frame must contain {FRAME_SIZE} samples")
        with self._lock:
            return self._is_speech_locked(arr)

    def probe_pcm(
        self,
        samples: np.ndarray,
        *,
        threshold: float | None = None,
    ) -> VADProbeResult:
        frames = list(_iter_frames(np.asarray(samples, dtype=np.float32).reshape(-1)))
        if not frames:
            return VADProbeResult(speech=False, prob=0.0)
        with self._lock:
            self._reset_locked()
            probs = [self._is_speech_locked(frame) for frame in frames]
        prob = max(probs) if probs else 0.0
        limit = self.threshold if threshold is None else float(threshold)
        return VADProbeResult(speech=prob >= limit, prob=float(prob))

    def probe_audio(
        self,
        audio_bytes: bytes,
        *,
        threshold: float | None = None,
    ) -> VADProbeResult:
        return self.probe_pcm(decode_audio_to_pcm16k_mono(audio_bytes), threshold=threshold)

    def _reset_locked(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)

    def _ensure_session_locked(self):
        if self._session is not None:
            return self._session
        if not self.available:
            raise VADUnavailable(self._unavailable_reason or "VAD unavailable")
        try:
            if self._session_factory is not None:
                session = self._session_factory(self.model_path)
            else:
                import onnxruntime as ort

                session = ort.InferenceSession(
                    str(self.model_path),
                    providers=["CPUExecutionProvider"],
                )
            _verify_silero_contract(session)
            self._session = session
            return session
        except VADUnavailable:
            raise
        except Exception as exc:
            self._unavailable_reason = str(exc)
            logger.warning("VAD session unavailable: %s", exc)
            raise VADUnavailable(str(exc)) from exc

    def _is_speech_locked(self, frame: np.ndarray) -> float:
        session = self._ensure_session_locked()
        feed = {
            "input": frame.reshape(1, FRAME_SIZE).astype(np.float32, copy=False),
            "state": self._state,
            "sr": np.array(SAMPLE_RATE, dtype=np.int64),
        }
        output, state = session.run(None, feed)
        self._state = np.asarray(state, dtype=np.float32)
        prob = float(np.asarray(output, dtype=np.float32).reshape(-1)[0])
        return max(0.0, min(1.0, prob))


def decode_audio_to_pcm16k_mono(audio_bytes: bytes) -> np.ndarray:
    try:
        import av
    except Exception as exc:
        raise VADUnavailable(f"Audio decoder unavailable: {exc}") from exc

    chunks: list[np.ndarray] = []
    try:
        with av.open(io.BytesIO(audio_bytes), mode="r") as container:
            audio_streams = [stream for stream in container.streams if stream.type == "audio"]
            if not audio_streams:
                raise ValueError("No audio stream found")
            resampler = av.audio.resampler.AudioResampler(
                format="flt",
                layout="mono",
                rate=SAMPLE_RATE,
            )
            for frame in container.decode(audio=0):
                for resampled in _resampled_frames(resampler.resample(frame)):
                    chunks.append(resampled.to_ndarray().reshape(-1).astype(np.float32, copy=False))
            for resampled in _resampled_frames(resampler.resample(None)):
                chunks.append(resampled.to_ndarray().reshape(-1).astype(np.float32, copy=False))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not decode audio for VAD: {exc}") from exc
    if not chunks:
        return np.array([], dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32, copy=False)


def _resampled_frames(value) -> Iterable[object]:
    if value is None:
        return ()
    if isinstance(value, list):
        return tuple(frame for frame in value if frame is not None)
    return (value,)


def _iter_frames(samples: np.ndarray) -> Iterable[np.ndarray]:
    if samples.size == 0:
        return
    for start in range(0, samples.size, FRAME_SIZE):
        frame = samples[start:start + FRAME_SIZE]
        if frame.size < FRAME_SIZE:
            padded = np.zeros(FRAME_SIZE, dtype=np.float32)
            padded[:frame.size] = frame
            frame = padded
        yield frame.astype(np.float32, copy=False)


def _verify_silero_contract(session) -> None:
    inputs = {meta.name for meta in session.get_inputs()}
    outputs = {meta.name for meta in session.get_outputs()}
    missing_inputs = {"input", "state", "sr"} - inputs
    missing_outputs = {"output", "stateN"} - outputs
    if missing_inputs or missing_outputs:
        raise VADUnavailable(
            f"Unexpected Silero VAD ONNX contract: missing inputs={sorted(missing_inputs)} "
            f"outputs={sorted(missing_outputs)}"
        )


_vad_singleton: SileroVAD | None = None


def get_vad_probe() -> SileroVAD:
    global _vad_singleton
    if _vad_singleton is None:
        _vad_singleton = SileroVAD()
    return _vad_singleton
