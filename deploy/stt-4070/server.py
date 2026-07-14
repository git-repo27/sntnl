import asyncio
import json
import logging
import os
import secrets
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket


TOKEN_PATH = Path(os.environ.get("SNTNL_STT_TOKEN_PATH", "~/.config/sntnl/stt-token")).expanduser()
MODEL_SIZE = os.environ.get("SNTNL_STT_MODEL", "small")
STREAM_PARTIAL_BYTES = 15000
INFERENCE_PRIORITY_FINAL = 0
INFERENCE_PRIORITY_REQUEST = 1
INFERENCE_PRIORITY_PARTIAL = 2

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


class _InferenceCoordinator:
    """Serialize access to one Whisper model while prioritizing final jobs.

    Native inference cannot be cancelled safely. A single app-owned worker
    keeps model calls out of the event loop, prevents concurrent access to the
    shared model, and lets finals jump ahead of queued requests/partials. The
    currently running call still finishes normally.
    """

    def __init__(self, app: FastAPI):
        self.app = app
        self._loop = None
        self._queue = None
        self._runner = None
        self._sequence = 0

    def _ensure_loop(self):
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
            self._queue = asyncio.PriorityQueue()
        elif self._loop is not loop:
            raise RuntimeError("STT inference coordinator used from multiple event loops")
        return loop

    def submit(self, audio: bytes, *, priority: int):
        loop = self._ensure_loop()
        future = loop.create_future()
        self._sequence += 1
        self._queue.put_nowait((priority, self._sequence, audio, future))
        if self._runner is None or self._runner.done():
            self._runner = loop.create_task(self._run())
        return future

    async def transcribe(self, audio: bytes, *, priority: int):
        return await self.submit(audio, priority=priority)

    async def _run(self):
        while True:
            try:
                _, _, audio, future = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                self._runner = None
                return

            try:
                if future.cancelled():
                    continue
                result = await asyncio.to_thread(
                    lambda: _get_transcriber(self.app).transcribe(audio)
                )
                if not future.done():
                    future.set_result(result)
            except asyncio.CancelledError:
                if not future.done():
                    future.cancel()
                raise
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
                else:
                    logger.exception("Unobserved STT inference failure")
            finally:
                self._queue.task_done()


def create_app(transcriber=None) -> FastAPI:
    app = FastAPI()
    app.state.transcriber = transcriber
    app.state.inference = _InferenceCoordinator(app)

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
        result = await app.state.inference.transcribe(
            audio,
            priority=INFERENCE_PRIORITY_REQUEST,
        )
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
        last_partial_bytes = 0
        partial_requested = asyncio.Event()
        stream_finished = False

        async def _send_partials() -> None:
            """Run at most one partial, followed by one coalesced latest pass."""
            nonlocal last_partial_bytes

            while True:
                await partial_requested.wait()
                partial_requested.clear()
                if stream_finished:
                    return

                # Take the snapshot only when a worker is available. While this
                # pass is in flight, the receive loop keeps extending ``audio``
                # and the Event coalesces every new threshold into one latest
                # pass instead of queueing stale full-buffer transcriptions.
                partial_audio = bytes(audio)
                if len(partial_audio) - last_partial_bytes < STREAM_PARTIAL_BYTES:
                    continue
                last_partial_bytes = len(partial_audio)

                started = time.monotonic()
                try:
                    result = await app.state.inference.transcribe(
                        partial_audio,
                        priority=INFERENCE_PRIORITY_PARTIAL,
                    )
                except Exception:
                    logger.exception("STT stream partial inference failed")
                    continue

                elapsed_ms = round((time.monotonic() - started) * 1000, 1)
                logger.info(
                    "STT stream_partial_ms=%.1f bytes=%d",
                    elapsed_ms,
                    len(partial_audio),
                )
                # An end frame has priority over an obsolete in-flight result.
                if stream_finished:
                    return
                await websocket.send_json(
                    {"type": "partial", "text": str(result.get("text", ""))}
                )

        partial_task = asyncio.create_task(_send_partials())
        final_future = None

        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return

                chunk = message.get("bytes")
                if chunk is not None:
                    audio.extend(chunk)
                    if len(audio) - last_partial_bytes >= STREAM_PARTIAL_BYTES:
                        partial_requested.set()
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
                break

            # Do not start the one coalesced pending partial after an end frame.
            # A running thread cannot be cancelled safely, so let at most that
            # one pass finish before giving the final snapshot exclusive use of
            # the transcriber.
            stream_finished = True
            partial_requested.set()
            started = time.monotonic()
            final_audio = bytes(audio)
            # Submit synchronously before yielding: if a partial is in flight,
            # this final is already at the head of the app-wide priority queue
            # before a watchdog fallback POST or another partial can enter.
            final_future = app.state.inference.submit(
                final_audio,
                priority=INFERENCE_PRIORITY_FINAL,
            )
            # Cancelling the task cancels a coordinator Future that is still
            # queued, so stale work is skipped. If native inference is already
            # running, the coordinator still lets that thread drain safely.
            partial_task.cancel()
            with suppress(asyncio.CancelledError):
                await partial_task
            result = await final_future
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            logger.info(
                "STT stream_final_ms=%.1f bytes=%d",
                elapsed_ms,
                len(final_audio),
            )
            await websocket.send_json(
                {
                    "type": "final",
                    "text": str(result.get("text", "")),
                    "inference_ms": result.get("inference_ms"),
                }
            )
            await websocket.close()
        finally:
            stream_finished = True
            partial_requested.set()
            if not partial_task.done():
                partial_task.cancel()
            with suppress(asyncio.CancelledError):
                await partial_task
            if final_future is not None and not final_future.done():
                final_future.cancel()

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
