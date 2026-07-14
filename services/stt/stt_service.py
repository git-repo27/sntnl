# services/stt/stt_service.py
"""Multi-provider Speech-to-Text service — dispatches to local Whisper, OpenAI-compatible API, or browser."""

import io
import logging
import httpx
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

HEALTH_TIMEOUT_S = 0.2
REMOTE_BUDGET_S = 1.5
HEALTHY_TTL_S = 10.0
DOWN_COOLDOWN_S = 30.0


class STTService:
    """Multi-provider STT service.

    Reads provider config from data/settings.json on each call.
    Providers:
      "disabled"        — no STT
      "browser"         — client-side Web Speech API (no server transcription)
      "local"           — faster-whisper on CPU/GPU
      "endpoint:<id>"   — OpenAI-compatible /audio/transcriptions via ModelEndpoint
    """

    def __init__(self):
        self._whisper_model = None  # lazy-init
        self._model_load_ms = None
        self._latency_runs = deque(maxlen=20)
        self._last_audio_s = None
        self._last_remote_audio_s = None
        self._remote_state = None
        self._remote_model = None
        self.last_engine = "local"

    # ── Settings ──

    def _load_settings(self) -> dict:
        from src.settings import load_settings
        saved = load_settings()
        return {
            "stt_enabled": saved.get("stt_enabled", False),
            "stt_provider": saved.get("stt_provider", "disabled"),
            "stt_model": saved.get("stt_model", "base"),
            "stt_language": saved.get("stt_language", ""),
            "stt_remote_url": saved.get("stt_remote_url", "http://127.0.0.1:17010"),
            "stt_remote_enabled": saved.get("stt_remote_enabled", True),
            "stt_remote_token_path": saved.get("stt_remote_token_path", "~/.config/sntnl/stt-token"),
            "voice_hotkey": saved.get("voice_hotkey", "Space"),
            "voice_hotkey_toggle": saved.get("voice_hotkey_toggle", False),
            "voice_input_device": saved.get("voice_input_device", ""),
        }

    def _server_available(self, settings: dict) -> bool:
        """Return whether the configured provider can transcribe server-side."""
        if settings.get("stt_enabled") is False:
            return False
        provider = settings["stt_provider"]
        if provider in ("disabled", "browser"):
            return False
        if provider == "local":
            return self._get_whisper() is not None
        if provider.startswith("endpoint:"):
            return True  # assume reachable
        return False

    @property
    def server_available(self) -> bool:
        return self._server_available(self._load_settings())

    @property
    def browser_mode(self) -> bool:
        settings = self._load_settings()
        return bool(
            settings.get("stt_enabled", False)
            and settings.get("stt_provider") == "browser"
        )

    @property
    def available(self) -> bool:
        """Compatibility alias for server-side transcription readiness."""
        return self.server_available

    # ── Local Whisper ──

    def _get_whisper(self):
        if self._whisper_model is None:
            load_started = time.monotonic()
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                logger.warning("faster-whisper not installed. Install with: pip install faster-whisper")
                return None
            try:
                settings = self._load_settings()
                model_size = settings.get("stt_model", "base")
                # faster-whisper runs on CTranslate2, not torch. torch is only
                # used (optionally) to detect a CUDA device for acceleration —
                # if it's missing or unusable we just run on CPU. Keeping this
                # probe separate (and tolerant of any failure, e.g. a broken
                # CUDA/torch install that raises OSError on import) means a
                # torch-less or torch-broken machine still does CPU
                # transcription instead of failing with a misleading
                # "faster-whisper not installed" error.
                try:
                    import torch
                    use_cuda = torch.cuda.is_available()
                except Exception:
                    use_cuda = False
                device = "cuda" if use_cuda else "cpu"
                compute_type = "float16" if device == "cuda" else "int8"
                # Prefer the local model cache with no network at all — the
                # HF hub otherwise phones home for etag checks on every model
                # load even when fully cached (observed live). Only fall back
                # to a network download the first time the model is missing.
                try:
                    self._whisper_model = WhisperModel(
                        model_size, device=device, compute_type=compute_type,
                        local_files_only=True,
                    )
                except Exception:
                    logger.info(f"Whisper model '{model_size}' not cached; downloading once")
                    self._whisper_model = WhisperModel(model_size, device=device, compute_type=compute_type)
                self._model_load_ms = round((time.monotonic() - load_started) * 1000, 1)
                logger.info(f"faster-whisper model '{model_size}' loaded on {device}")
            except Exception as e:
                logger.error(f"Failed to load whisper model: {e}")
                return None
        return self._whisper_model

    def _transcribe_local(self, audio_bytes: bytes, language: str = "") -> Optional[str]:
        self._last_audio_s = None
        model = self._get_whisper()
        if not model:
            return None
        tmp_path = None
        try:
            # Write to temp file (faster-whisper needs a file path or file-like)
            with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                tmp.write(audio_bytes)
                tmp_path = tmp.name

            kwargs = {}
            if language:
                kwargs["language"] = language

            segments, info = model.transcribe(tmp_path, **kwargs)
            duration = getattr(info, "duration", None)
            if duration is not None:
                try:
                    self._last_audio_s = float(duration)
                except (TypeError, ValueError):
                    self._last_audio_s = None
            text = " ".join(seg.text.strip() for seg in segments)

            logger.info(f"Local STT: {len(text)} chars, lang={info.language}, prob={info.language_probability:.2f}")
            return text
        except Exception as e:
            logger.error(f"Local STT transcription failed: {e}", exc_info=True)
            return None
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)

    # ── Remote 4070 STT ──

    def _remote_url(self) -> str:
        settings = self._load_settings()
        return str(settings.get("stt_remote_url") or "http://127.0.0.1:17010").rstrip("/")

    def _read_remote_token(self) -> Optional[str]:
        settings = self._load_settings()
        token_path = Path(settings.get("stt_remote_token_path") or "~/.config/sntnl/stt-token").expanduser()
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        return token or None

    def _remote_headers(self) -> Optional[Dict[str, str]]:
        token = self._read_remote_token()
        if not token:
            return None
        return {"Authorization": f"Bearer {token}"}

    def _mark_remote_down(self):
        self._remote_state = {"ok": False, "checked_at": time.monotonic()}
        self._remote_model = None

    def _remote_ready(self) -> bool:
        settings = self._load_settings()
        if not settings.get("stt_remote_enabled", True):
            return False

        headers = self._remote_headers()
        if not headers:
            return False

        now = time.monotonic()
        st = self._remote_state
        if st and (
            (st["ok"] and now - st["checked_at"] < HEALTHY_TTL_S)
            or (not st["ok"] and now - st["checked_at"] < DOWN_COOLDOWN_S)
        ):
            return st["ok"]

        ok = False
        try:
            r = httpx.get(self._remote_url() + "/health", headers=headers, timeout=HEALTH_TIMEOUT_S)
            ok = r.status_code == 200
            self._remote_model = r.json().get("model") if ok else None
        except Exception:
            ok = False
            self._remote_model = None
        self._remote_state = {"ok": ok, "checked_at": now}
        return ok

    def _transcribe_remote(self, audio_bytes: bytes) -> str:
        self._last_remote_audio_s = None
        headers = self._remote_headers()
        if not headers:
            raise RuntimeError("remote STT token unavailable")

        r = httpx.post(
            self._remote_url() + "/transcribe",
            headers=headers,
            content=audio_bytes,
            timeout=REMOTE_BUDGET_S,
        )
        if r.status_code != 200:
            raise RuntimeError(f"remote STT returned {r.status_code}")

        result = r.json()
        duration = result.get("duration_s")
        if duration is not None:
            try:
                self._last_remote_audio_s = float(duration)
            except (TypeError, ValueError):
                self._last_remote_audio_s = None
        return str(result.get("text", ""))

    # ── API endpoint ──

    def _transcribe_api(self, audio_bytes: bytes, endpoint_id: str, model: str, language: str = "") -> Optional[str]:
        from src.database import SessionLocal, ModelEndpoint

        db = SessionLocal()
        try:
            ep = db.query(ModelEndpoint).filter(ModelEndpoint.id == endpoint_id).first()
            if not ep:
                logger.error(f"STT endpoint {endpoint_id} not found")
                return None
            base_url = ep.base_url.rstrip("/")
            api_key = ep.api_key
        finally:
            db.close()

        url = base_url + "/audio/transcriptions"
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        files = {"file": ("audio.webm", io.BytesIO(audio_bytes), "audio/webm")}
        data = {"model": model or "whisper-1"}
        if language:
            data["language"] = language

        try:
            r = httpx.post(url, headers=headers, files=files, data=data, timeout=60)
            r.raise_for_status()
            result = r.json()
            text = result.get("text", "")
            logger.info(f"API STT: {len(text)} chars from {base_url}")
            return text
        except Exception as e:
            logger.error(f"API STT transcription failed: {e}")
            return None

    # ── Public interface ──

    def _record_latency(self, ms: float, audio_s: Optional[float], provider: str, model: str):
        self._latency_runs.append({
            "ms": round(ms, 1),
            "audio_s": audio_s,
            "provider": provider,
            "model": model,
            "ts": time.monotonic(),
        })

    def transcribe(self, audio_bytes: bytes) -> Optional[str]:
        settings = self._load_settings()
        if settings.get("stt_enabled") is False:
            return None
        provider = settings["stt_provider"]
        model = settings["stt_model"]
        language = settings.get("stt_language", "")

        if provider in ("disabled", "browser"):
            return None

        started = time.monotonic()
        audio_s = None
        recorded_provider = provider
        recorded_model = model
        if provider == "local":
            text = None
            if settings.get("stt_remote_enabled", True) and self._read_remote_token() and self._remote_ready():
                try:
                    text = self._transcribe_remote(audio_bytes)
                    audio_s = self._last_remote_audio_s
                    recorded_provider = "remote"
                    recorded_model = self._remote_model or model
                    self.last_engine = "4070"
                except Exception:
                    self._mark_remote_down()

            if recorded_provider != "remote":
                text = self._transcribe_local(audio_bytes, language)
                audio_s = self._last_audio_s
                recorded_provider = "local"
                recorded_model = model
                self.last_engine = "local"
        elif provider.startswith("endpoint:"):
            endpoint_id = provider.split(":", 1)[1]
            text = self._transcribe_api(audio_bytes, endpoint_id, model, language)
            self.last_engine = "endpoint"
        else:
            logger.error(f"Unknown STT provider: {provider}")
            return None
        self._record_latency((time.monotonic() - started) * 1000, audio_s, recorded_provider, recorded_model)
        return text

    def get_stats(self) -> Dict[str, Any]:
        settings = self._load_settings()
        provider = settings["stt_provider"]
        stt_enabled = settings.get("stt_enabled", False)
        server_available = self._server_available(settings)
        browser_mode = bool(stt_enabled and provider == "browser")
        # If toggle is off, report as disabled
        effective_provider = provider if stt_enabled else "disabled"
        runs = len(self._latency_runs)
        last_latency_ms = self._latency_runs[-1]["ms"] if runs else None
        avg_latency_ms = round(sum(run["ms"] for run in self._latency_runs) / runs, 1) if runs else None
        streaming = False
        if stt_enabled and provider == "local" and settings.get("stt_remote_enabled", True):
            streaming = self._remote_ready()

        stats = {
            # ``available`` remains for older clients, but now means the same
            # honest thing as ``server_available``. Browser Web Speech is a
            # separate client-side capability and cannot satisfy API calls.
            "available": server_available,
            "server_available": server_available,
            "browser_mode": browser_mode,
            "provider": effective_provider,
            "model": settings["stt_model"],
            "language": settings.get("stt_language", ""),
            "engine": self.last_engine,
            "streaming": bool(streaming),
            "remote_available": bool(
                settings.get("stt_remote_enabled", True)
                and self._read_remote_token()
                and self._remote_state
                and self._remote_state.get("ok")
            ),
            "remote_model": self._remote_model,
            "last_latency_ms": last_latency_ms,
            "avg_latency_ms": avg_latency_ms,
            "runs": runs,
            "model_load_ms": self._model_load_ms,
            "voice_hotkey": settings.get("voice_hotkey", "Space"),
            "voice_hotkey_toggle": bool(settings.get("voice_hotkey_toggle", False)),
            "voice_input_device": settings.get("voice_input_device", ""),
        }

        if provider == "local":
            whisper = self._get_whisper()
            stats["model_loaded"] = whisper is not None
        elif provider == "browser":
            stats["model"] = "Browser (Web Speech API)"
        elif provider.startswith("endpoint:"):
            stats["endpoint_id"] = provider.split(":", 1)[1]

        return stats


# Module-level singleton
_stt_service = None

def get_stt_service() -> STTService:
    global _stt_service
    if _stt_service is None:
        _stt_service = STTService()
    return _stt_service
