import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request


TOKEN_PATH = Path(os.environ.get("SNTNL_STT_TOKEN_PATH", "~/.config/sntnl/stt-token")).expanduser()
MODEL_SIZE = os.environ.get("SNTNL_STT_MODEL", "small")

logger = logging.getLogger("sntnl.stt4070")


def _detect_device() -> str:
    try:
        import torch

        use_cuda = torch.cuda.is_available()
    except Exception:
        use_cuda = False
    return "cuda" if use_cuda else "cpu"


class WhisperTranscriber:
    def __init__(self, model_size: str = MODEL_SIZE):
        self.model_size = model_size
        self.device = _detect_device()
        self.compute_type = "float16" if self.device == "cuda" else "int8"
        self._model = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is not None:
            return self._model

        load_started = time.monotonic()
        from faster_whisper import WhisperModel

        try:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                local_files_only=True,
            )
        except Exception:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )

        load_ms = (time.monotonic() - load_started) * 1000
        logger.info("Whisper load_ms=%.1f", load_ms)
        return self._model

    def transcribe(self, audio: bytes) -> dict[str, Any]:
        model = self._load()
        tmp_path = None
        started = time.monotonic()
        try:
            with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                tmp.write(audio)
                tmp_path = tmp.name

            segments, info = model.transcribe(tmp_path)
            text = " ".join(segment.text.strip() for segment in segments)
            language = getattr(info, "language", "")
            duration = getattr(info, "duration", None)
            try:
                duration_s = float(duration) if duration is not None else None
            except (TypeError, ValueError):
                duration_s = None
            inference_ms = round((time.monotonic() - started) * 1000, 1)

            logger.info("STT inference_ms=%.1f", inference_ms)
            return {
                "text": text,
                "language": language,
                "duration_s": duration_s,
                "inference_ms": inference_ms,
            }
        except Exception:
            logger.exception("STT inference failed")
            raise
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)


def _get_transcriber(app: FastAPI):
    if app.state.transcriber is None:
        app.state.transcriber = WhisperTranscriber()
    return app.state.transcriber


def create_app(transcriber=None) -> FastAPI:
    app = FastAPI()
    app.state.transcriber = transcriber

    def _check_token(authorization: str | None):
        expected = TOKEN_PATH.read_text(encoding="utf-8").strip() if TOKEN_PATH.exists() else ""
        supplied = (authorization or "").removeprefix("Bearer ").strip()
        if not expected or not supplied or not secrets.compare_digest(expected, supplied):
            raise HTTPException(401, "bad token")

    @app.get("/health")
    def health(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        t = _get_transcriber(app)
        return {"status": "ok", "model": t.model_size, "device": t.device, "loaded": t.loaded}

    @app.post("/transcribe")
    async def transcribe(request: Request, authorization: str | None = Header(default=None)):
        _check_token(authorization)
        audio = await request.body()
        if not audio:
            raise HTTPException(400, "empty audio")
        started = time.monotonic()
        result = _get_transcriber(app).transcribe(audio)
        total_ms = round((time.monotonic() - started) * 1000, 1)
        logger.info("STT request_ms=%.1f", total_ms)
        return result

    return app


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    # Preload at service start: the ThinkPad router gives remote transcription
    # a 1.5 s budget, so a lazy first-utterance model load would always fail
    # over to local and waste the fast path until the second try.
    preloaded = WhisperTranscriber()
    preloaded._load()
    app.state.transcriber = preloaded
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=7010)
