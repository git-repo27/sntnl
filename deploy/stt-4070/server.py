import logging
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket


TOKEN_PATH = Path(os.environ.get("SNTNL_STT_TOKEN_PATH", "~/.config/sntnl/stt-token")).expanduser()
MODEL_SIZE = os.environ.get("SNTNL_STT_MODEL", "small")
STREAM_PARTIAL_BYTES = 15000

logger = logging.getLogger("sntnl.stt4070")


def _detect_device() -> str:
    # ctranslate2 ships with faster-whisper and reports CUDA devices without
    # torch — this venv deliberately has no torch, so probe ctranslate2 first.
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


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

    def _token_matches(supplied: str | None) -> bool:
        expected = TOKEN_PATH.read_text(encoding="utf-8").strip() if TOKEN_PATH.exists() else ""
        return bool(expected and supplied and secrets.compare_digest(expected, supplied))

    def _check_token(authorization: str | None):
        supplied = (authorization or "").removeprefix("Bearer ").strip()
        if not _token_matches(supplied):
            raise HTTPException(401, "bad token")

    async def _stream_auth_ok(websocket: WebSocket) -> bool:
        message = await websocket.receive()
        if message.get("type") == "websocket.disconnect":
            return False
        text = message.get("text")
        if not isinstance(text, str):
            return False
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return False
        if not isinstance(payload, dict) or payload.get("type") != "auth":
            return False
        token = payload.get("token")
        return isinstance(token, str) and _token_matches(token)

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

    @app.websocket("/stream")
    async def stream(websocket: WebSocket):
        await websocket.accept()
        if not await _stream_auth_ok(websocket):
            await websocket.close(code=1008)
            return

        audio = bytearray()
        last_pass_bytes = 0

        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return

            chunk = message.get("bytes")
            if chunk is not None:
                audio.extend(chunk)
                if len(audio) - last_pass_bytes >= STREAM_PARTIAL_BYTES:
                    started = time.monotonic()
                    result = _get_transcriber(app).transcribe(bytes(audio))
                    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
                    last_pass_bytes = len(audio)
                    logger.info("STT stream_partial_ms=%.1f bytes=%d", elapsed_ms, len(audio))
                    await websocket.send_json({"type": "partial", "text": str(result.get("text", ""))})
                continue

            text = message.get("text")
            if not isinstance(text, str):
                await websocket.close(code=1008)
                return
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                await websocket.close(code=1008)
                return
            if not isinstance(payload, dict) or payload.get("type") != "end":
                await websocket.close(code=1008)
                return

            started = time.monotonic()
            result = _get_transcriber(app).transcribe(bytes(audio))
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            logger.info("STT stream_final_ms=%.1f bytes=%d", elapsed_ms, len(audio))
            await websocket.send_json(
                {
                    "type": "final",
                    "text": str(result.get("text", "")),
                    "inference_ms": result.get("inference_ms"),
                }
            )
            await websocket.close()
            return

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

    uvicorn.run(app, host="127.0.0.1", port=17011)
