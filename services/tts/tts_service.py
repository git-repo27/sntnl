# src/tts_service.py
"""Multi-provider TTS service — dispatches to local Kokoro, OpenAI-compatible API, or browser."""

import io
import wave
import logging
import hashlib
import json
import os
import re
import time
import httpx
from collections import deque
from pathlib import Path
from typing import Optional, Dict, Any

from src.constants import DATA_DIR, TTS_CACHE_DIR

logger = logging.getLogger(__name__)

KOKORO_ONNX_MODEL_PATH = Path(DATA_DIR) / "models" / "tts" / "kokoro-v1.0.onnx"
KOKORO_ONNX_VOICES_PATH = Path(DATA_DIR) / "models" / "tts" / "voices-v1.0.bin"
ESPEAK_NG_DATA_PATH = "/usr/lib/x86_64-linux-gnu/espeak-ng-data"
_SENTENCE_RE = re.compile(r"[^.!?]+(?:[.!?]+|$)")

# Generated speech is a disposable acceleration cache, not permanent data.
# Bound both its lifetime and cardinality so unattended use cannot grow the
# cache directory forever.  File mtimes are refreshed on hits and therefore
# double as a process-independent LRU ordering.
TTS_CACHE_MAX_ENTRIES = 256
TTS_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
_TTS_CACHE_SUFFIXES = {".mp3", ".wav"}


def _safe_speed(value, default: float = 1.0) -> float:
    """Parse the stored tts_speed defensively. The settings layer tolerates
    corrupt/agent-written config, so a non-numeric or empty value (e.g. an agent
    setting "speech speed" = "fast", or a hand-edited settings.json) must not
    crash synthesis or the stats endpoint with a ValueError."""
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return default
    return speed if speed > 0 else default


def _split_sentences(text: str) -> list[str]:
    clean = str(text or "").strip()
    if not clean:
        return []
    parts = [match.group(0).strip() for match in _SENTENCE_RE.finditer(clean)]
    return [part for part in parts if part] or [clean]


def _concatenate_wav(chunks: list[bytes]) -> Optional[bytes]:
    if not chunks:
        return None
    if len(chunks) == 1:
        return chunks[0]

    params = None
    frames = []
    try:
        for chunk in chunks:
            with wave.open(io.BytesIO(chunk), "rb") as wf:
                current = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getcomptype(), wf.getcompname())
                if params is None:
                    params = current
                elif current != params:
                    logger.error("Cannot concatenate Kokoro WAV chunks with mismatched parameters")
                    return None
                frames.append(wf.readframes(wf.getnframes()))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(params[0])
            wf.setsampwidth(params[1])
            wf.setframerate(params[2])
            wf.setcomptype(params[3], params[4])
            for frame in frames:
                wf.writeframes(frame)
        return buf.getvalue()
    except (EOFError, wave.Error) as e:
        logger.error(f"Failed to concatenate Kokoro WAV chunks: {e}")
        return None


class TTSService:
    """Multi-provider TTS service.

    Reads provider config from data/settings.json on each call.
    Providers:
      "disabled"        — no TTS
      "browser"         — client-side Web Speech API (no server synthesis)
      "local"           — Kokoro-82M on GPU
      "endpoint:<id>"   — OpenAI-compatible /audio/speech via ModelEndpoint
    """

    def __init__(
        self,
        cache_dir: str = TTS_CACHE_DIR,
        *,
        cache_max_entries: int = TTS_CACHE_MAX_ENTRIES,
        cache_ttl_seconds: float = TTS_CACHE_TTL_SECONDS,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_max_entries = max(1, int(cache_max_entries))
        self.cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._kokoro = None  # lazy-init
        self._model_load_ms = None
        self._latency_runs = deque(maxlen=20)

    # ── Settings ──

    def _load_settings(self) -> dict:
        from src.settings import load_settings
        saved = load_settings()
        return {
            "tts_enabled": saved.get("tts_enabled", True),
            "tts_provider": saved.get("tts_provider", "disabled"),
            "tts_model": saved.get("tts_model", "tts-1"),
            "tts_voice": saved.get("tts_voice", "alloy"),
            "tts_speed": saved.get("tts_speed", "1"),
        }

    @staticmethod
    def _browser_mode(settings: dict) -> bool:
        return settings.get("tts_enabled") is not False and settings["tts_provider"] == "browser"

    @property
    def browser_mode(self) -> bool:
        return self._browser_mode(self._load_settings())

    def _server_available(self, settings: dict) -> bool:
        """Return server readiness for one internally consistent settings snapshot."""
        if settings.get("tts_enabled") is False:
            return False
        provider = settings["tts_provider"]
        if provider == "disabled":
            return False
        if provider == "browser":
            return False  # handled client-side; server synthesis cannot serve it
        if provider == "local":
            kokoro = self._get_kokoro()
            return kokoro is not None and kokoro.available
        if provider.startswith("endpoint:"):
            return True  # assume reachable; errors surface at synthesis time
        return False

    @property
    def server_available(self) -> bool:
        return self._server_available(self._load_settings())

    @property
    def available(self) -> bool:
        """Compatibility alias for server-side synthesis readiness."""
        return self.server_available

    # ── Cache ──

    def _cache_key(self, text: str, provider: str, model: str, voice: str, speed: float = 1.0) -> str:
        # JSON array boundaries keep arbitrary provider/model/voice text from
        # aliasing another profile (delimiter-joined fields are ambiguous).
        raw = json.dumps(
            [provider, model, voice, speed, text],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode()).hexdigest()

    def _cache_files(self) -> list[Path]:
        return [
            path for path in self.cache_dir.iterdir()
            if path.is_file() and path.suffix.lower() in _TTS_CACHE_SUFFIXES
        ]

    def _evict_cache(self) -> int:
        """Remove expired entries, then least-recently-used overflow entries."""
        now = time.time()
        live: list[tuple[int, Path]] = []
        evicted = 0

        for path in self._cache_files():
            try:
                stat = path.stat()
                if self.cache_ttl_seconds and now - stat.st_mtime > self.cache_ttl_seconds:
                    path.unlink()
                    evicted += 1
                    continue
                live.append((stat.st_mtime_ns, path))
            except FileNotFoundError:
                continue

        overflow = max(0, len(live) - self.cache_max_entries)
        for _, path in sorted(live, key=lambda item: item[0])[:overflow]:
            try:
                path.unlink()
                evicted += 1
            except FileNotFoundError:
                pass

        if evicted:
            logger.info("Evicted %d cached TTS file(s)", evicted)
        return evicted

    def _get_cached(self, key: str) -> Optional[bytes]:
        self._evict_cache()
        for ext in (".mp3", ".wav"):
            path = self.cache_dir / f"{key}{ext}"
            try:
                data = path.read_bytes()
                os.utime(path, None)
                return data
            except FileNotFoundError:
                continue
        return None

    def _put_cache(self, key: str, data: bytes):
        ext = ".mp3" if (len(data) >= 3 and (data[:3] == b'ID3' or (data[0] == 0xff and (data[1] & 0xe0) == 0xe0))) else ".wav"
        path = self.cache_dir / f"{key}{ext}"
        other_path = self.cache_dir / f"{key}{'.wav' if ext == '.mp3' else '.mp3'}"
        try:
            other_path.unlink()
        except FileNotFoundError:
            pass
        path.write_bytes(data)
        self._evict_cache()

    def clear_cache(self):
        count = 0
        for f in self.cache_dir.glob("*.*"):
            f.unlink()
            count += 1
        logger.info(f"Cleared {count} cached TTS files")

    # ── Kokoro (local) ──

    def _get_kokoro(self):
        if self._kokoro is None:
            cuda_pipeline = _KokoroPipeline()
            self._kokoro = cuda_pipeline if cuda_pipeline.available else _KokoroOnnxPipeline()
            self._model_load_ms = getattr(self._kokoro, "model_load_ms", None)
        return self._kokoro

    def _synthesize_local(self, text: str, voice: str, speed: float) -> Optional[bytes]:
        kokoro = self._get_kokoro()
        if not (kokoro and kokoro.available):
            logger.warning("Kokoro TTS not available")
            return None

        chunks = []
        for sentence in _split_sentences(text):
            if getattr(kokoro, "supports_speed", False):
                chunk = kokoro.synthesize_raw(sentence, voice, speed)
            else:
                chunk = kokoro.synthesize_raw(sentence, voice)
            if not chunk:
                return None
            chunks.append(chunk)
        return _concatenate_wav(chunks)

    # ── API endpoint ──

    def _synthesize_api(self, text: str, endpoint_id: str, model: str, voice: str, speed: float = 1.0) -> Optional[bytes]:
        from src.database import SessionLocal, ModelEndpoint

        db = SessionLocal()
        try:
            ep = db.query(ModelEndpoint).filter(ModelEndpoint.id == endpoint_id).first()
            if not ep:
                logger.error(f"TTS endpoint {endpoint_id} not found")
                return None
            base_url = ep.base_url.rstrip("/")
            api_key = ep.api_key
        finally:
            db.close()

        url = base_url + "/audio/speech"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": "mp3",
            "speed": speed,
        }

        try:
            r = httpx.post(url, json=payload, headers=headers, timeout=60)
            r.raise_for_status()
            logger.info(f"API TTS: {len(r.content)} bytes from {base_url}")
            return r.content
        except Exception as e:
            logger.error(f"API TTS synthesis failed: {e}")
            return None

    # ── Public interface ──

    def _record_latency(self, ms: float, provider: str, model: str):
        self._latency_runs.append({
            "ms": round(ms, 1),
            "provider": provider,
            "model": model,
            "ts": time.monotonic(),
        })

    def synthesize(self, text: str, use_cache: bool = True) -> Optional[bytes]:
        settings = self._load_settings()
        if settings.get("tts_enabled") is False:
            return None
        provider = settings["tts_provider"]
        model = settings["tts_model"]
        voice = settings["tts_voice"]
        speed = _safe_speed(settings.get("tts_speed", "1"))

        if provider in ("disabled", "browser"):
            return None

        if len(text) > 5000:
            text = text[:5000]

        started = time.monotonic()
        try:
            if use_cache:
                key = self._cache_key(text, provider, model, voice, speed)
                cached = self._get_cached(key)
                if cached:
                    logger.info(f"TTS cache hit ({len(text)} chars)")
                    return cached

            audio_data = None

            if provider == "local":
                audio_data = self._synthesize_local(text, voice, speed)
            elif provider.startswith("endpoint:"):
                endpoint_id = provider.split(":", 1)[1]
                audio_data = self._synthesize_api(text, endpoint_id, model, voice, speed)
            else:
                logger.error(f"Unknown TTS provider: {provider}")
                return None

            if audio_data and use_cache:
                key = self._cache_key(text, provider, model, voice, speed)
                self._put_cache(key, audio_data)

            return audio_data
        finally:
            self._record_latency((time.monotonic() - started) * 1000, provider, model)

    def synthesize_to_base64(self, text: str) -> Optional[str]:
        import base64
        audio = self.synthesize(text)
        if audio:
            return base64.b64encode(audio).decode("utf-8")
        return None

    def set_voice(self, voice: str):
        """Legacy no-op — voice is now managed via admin settings."""

    def get_stats(self) -> Dict[str, Any]:
        settings = self._load_settings()
        provider = settings["tts_provider"]

        cache_files = self._cache_files()
        cache_size = sum(f.stat().st_size for f in cache_files)

        browser_mode = self._browser_mode(settings)
        server_available = self._server_available(settings)
        runs = len(self._latency_runs)
        last_latency_ms = self._latency_runs[-1]["ms"] if runs else None
        avg_latency_ms = round(sum(run["ms"] for run in self._latency_runs) / runs, 1) if runs else None
        stats = {
            "available": server_available,
            "ready": server_available,
            "server_available": server_available,
            "browser_mode": browser_mode,
            "provider": provider,
            "model": settings["tts_model"],
            "voice": settings["tts_voice"],
            "speed": _safe_speed(settings.get("tts_speed", "1")),
            "cache_entries": len(cache_files),
            "cache_size_mb": round(cache_size / (1024 * 1024), 2),
            "last_latency_ms": last_latency_ms,
            "avg_latency_ms": avg_latency_ms,
            "runs": runs,
            "model_load_ms": self._model_load_ms,
        }

        if provider == "local":
            kokoro = self._get_kokoro()
            stats["model_load_ms"] = getattr(kokoro, "model_load_ms", self._model_load_ms) if kokoro else self._model_load_ms
            stats["model"] = getattr(kokoro, "label", None) or ("Kokoro-82M (GPU)" if (kokoro and kokoro.available) else "Kokoro (not loaded)")
        elif provider == "browser":
            stats["model"] = "Browser (Web Speech API)"
        elif provider.startswith("endpoint:"):
            stats["endpoint_id"] = provider.split(":", 1)[1]

        return stats


class _KokoroOnnxPipeline:
    """Encapsulates the Kokoro ONNX CPU pipeline."""

    supports_speed = True
    label = "Kokoro ONNX CPU"

    def __init__(
        self,
        model_path: Path | str = KOKORO_ONNX_MODEL_PATH,
        voices_path: Path | str = KOKORO_ONNX_VOICES_PATH,
    ):
        self.model_path = Path(model_path)
        self.voices_path = Path(voices_path)
        self.model = None
        self.available = False
        self.model_load_ms = None
        self._init()

    def _init(self):
        missing = [str(path) for path in (self.model_path, self.voices_path) if not path.exists()]
        if missing:
            logger.warning(
                "Kokoro ONNX TTS model files missing: %s; local CPU TTS unavailable (no download attempted)",
                ", ".join(missing),
            )
            return

        load_started = time.monotonic()
        try:
            from kokoro_onnx import Kokoro
            from kokoro_onnx.config import EspeakConfig
            import espeakng_loader

            # espeakng-loader's py3.14 wheel bakes a broken CI data path, so
            # use its bundled library with the system espeak-ng-data directory.
            espeak_config = EspeakConfig(
                lib_path=espeakng_loader.get_library_path(),
                data_path=ESPEAK_NG_DATA_PATH,
            )
            self.model = Kokoro(str(self.model_path), str(self.voices_path), espeak_config=espeak_config)
            self.model_load_ms = round((time.monotonic() - load_started) * 1000, 1)
            self.available = True
            logger.info("Kokoro ONNX TTS pipeline loaded on CPU")
        except ImportError as e:
            logger.warning(f"kokoro-onnx TTS not available: {e}")
            logger.warning("Install with: pip install kokoro-onnx==0.4.7")
        except Exception as e:
            logger.error(f"Kokoro ONNX init failed: {e}", exc_info=True)

    def synthesize_raw(self, text: str, voice: str = "af_heart", speed: float = 1.0) -> Optional[bytes]:
        if not self.available:
            return None
        try:
            import numpy as np

            clamped_speed = min(2.0, max(0.5, _safe_speed(speed)))
            audio, sample_rate = self.model.create(text, voice=voice, speed=clamped_speed, lang="en-us")
            audio = np.asarray(audio, dtype=np.float32)
            if audio.size == 0:
                return None

            pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(int(sample_rate))
                wf.writeframes(pcm.tobytes())
            return buf.getvalue()
        except Exception as e:
            logger.error(f"Kokoro ONNX synthesis failed: {e}", exc_info=True)
            return None


class _KokoroPipeline:
    """Encapsulates the Kokoro-82M local GPU pipeline."""

    def __init__(self):
        self.pipeline = None
        self.available = False
        self.device = None
        self._init()

    def _init(self):
        try:
            import torch
            from kokoro import KPipeline

            if not torch.cuda.is_available():
                logger.warning("CUDA not available for Kokoro TTS")
                return

            self.device = torch.device("cuda:0")
            with torch.cuda.device(0):
                self.pipeline = KPipeline(lang_code="a")
                if hasattr(self.pipeline, "model"):
                    self.pipeline.model = self.pipeline.model.to(self.device)
            self.available = True
            logger.info("Kokoro-82M TTS pipeline loaded")
        except ImportError as e:
            logger.warning(f"Kokoro TTS not available: {e}")
            logger.warning("Install with: pip install kokoro soundfile")
        except Exception as e:
            logger.error(f"Kokoro init failed: {e}", exc_info=True)

    def synthesize_raw(self, text: str, voice: str = "af_heart") -> Optional[bytes]:
        if not self.available:
            return None
        try:
            import torch
            import numpy as np

            with torch.cuda.device(self.device):
                chunks = []
                for _, _, audio in self.pipeline(text, voice=voice):
                    chunks.append(audio)

            if not chunks:
                return None

            full = np.concatenate(chunks)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes((full * 32767).astype(np.int16).tobytes())
            return buf.getvalue()
        except Exception as e:
            logger.error(f"Kokoro synthesis failed: {e}", exc_info=True)
            return None


# Module-level singleton
_tts_service = None

def get_tts_service() -> TTSService:
    global _tts_service
    if _tts_service is None:
        _tts_service = TTSService()
    return _tts_service
