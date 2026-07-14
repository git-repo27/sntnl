# routes/stt_routes.py
"""STT API routes — multi-provider (local Whisper, API endpoint, browser)."""

import asyncio
import json
import logging
from urllib.parse import urlparse, urlunparse

import websockets
from fastapi import APIRouter, HTTPException, Request, UploadFile, File, WebSocket
from starlette.websockets import WebSocketDisconnect

from src.upload_limits import read_upload_limited, STT_MAX_AUDIO_BYTES
from src.auth_helpers import require_user_or_scope
from routes.auth_routes import SESSION_COOKIE

logger = logging.getLogger(__name__)

BROWSER_STT_SERVER_MESSAGE = (
    "Browser STT is client-side only; STT server endpoints are unavailable"
)
STT_SERVICE_CALL_TIMEOUT_SECONDS = 65.0
STT_STREAM_SETUP_TIMEOUT_SECONDS = 5.0


def _consume_task_result(task: asyncio.Task) -> None:
    """Retrieve a detached timed-out worker result to avoid task warnings."""

    try:
        task.result()
    except BaseException:
        pass


async def _call_sync(
    func,
    *args,
    timeout: float | None = None,
    lock: asyncio.Lock | None = None,
):
    """Run one synchronous STT/VAD service call without blocking the loop."""

    if timeout is None:
        timeout = STT_SERVICE_CALL_TIMEOUT_SECONDS
    state = {"started": False}

    async def _run():
        if lock is None:
            state["started"] = True
            return await asyncio.to_thread(func, *args)
        async with lock:
            state["started"] = True
            return await asyncio.to_thread(func, *args)

    # Shield the worker-owning task so a request timeout/disconnect does not
    # release the serialization lock while uncancellable thread work is still
    # touching the lazy model instance.
    task = asyncio.create_task(_run())
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
    except BaseException:
        # A call still queued on the lock has not touched the service and can
        # be cancelled. Once its thread starts, leave the task alive so the
        # lock remains held until that uncancellable work really finishes.
        if not state["started"]:
            task.cancel()
        task.add_done_callback(_consume_task_result)
        raise


def _server_state(stt_service) -> tuple[bool, bool]:
    """Read provider readiness in one worker-thread settings snapshot."""

    browser_mode = bool(getattr(stt_service, "browser_mode", False))
    if browser_mode:
        return True, False
    server_available = getattr(stt_service, "server_available", None)
    if server_available is None:
        server_available = getattr(stt_service, "available", False)
    return False, bool(server_available)


def _transcribe_with_engine(stt_service, audio_bytes: bytes):
    """Capture mutable engine state before releasing the service-call lock."""

    text = stt_service.transcribe(audio_bytes)
    return text, stt_service.last_engine


def _reject_cross_site(request: Request):
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site request rejected")


def _authenticate_stream_websocket(websocket: WebSocket) -> None:
    auth_manager = getattr(websocket.app.state, "auth_manager", None)
    if auth_manager:
        token = websocket.cookies.get(SESSION_COOKIE)
        if not auth_manager.validate_token(token):
            raise HTTPException(403, "Not authenticated")
        websocket.state.current_user = auth_manager.get_username_for_token(token)
        websocket.state.api_token = False

    _reject_cross_site(websocket)


def _remote_stream_url(remote_url: str) -> str:
    parsed = urlparse(remote_url.rstrip("/") + "/stream")
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunparse(parsed._replace(scheme=scheme))


async def _close_websocket(websocket: WebSocket, code: int) -> None:
    try:
        await websocket.close(code=code)
    except RuntimeError:
        pass


async def _pump_client_to_remote(client_ws: WebSocket, remote_ws) -> None:
    frames = 0
    while True:
        message = await client_ws.receive()
        if message.get("type") == "websocket.disconnect":
            logger.info("STT stream: client disconnected after %d frames in", frames)
            return
        data = message.get("bytes")
        if data is not None:
            frames += 1
            await remote_ws.send(data)
            continue
        text = message.get("text")
        if text is not None:
            frames += 1
            await remote_ws.send(text)


async def _pump_remote_to_client(client_ws: WebSocket, remote_ws) -> None:
    frames = 0
    async for message in remote_ws:
        frames += 1
        if isinstance(message, bytes):
            await client_ws.send_bytes(message)
        else:
            await client_ws.send_text(str(message))
    logger.info("STT stream: remote finished after %d frames out", frames)


def setup_stt_routes(stt_service, vad_probe=None):
    """Setup STT routes with the provided STT service"""
    router = APIRouter(prefix="/api/stt", tags=["stt"])
    stt_call_lock = asyncio.Lock()
    vad_call_lock = asyncio.Lock()

    async def _call_stt(func, *args, timeout: float | None = None):
        return await _call_sync(
            func,
            *args,
            timeout=timeout,
            lock=stt_call_lock,
        )

    async def _call_vad(func, *args, timeout: float | None = None):
        return await _call_sync(
            func,
            *args,
            timeout=timeout,
            lock=vad_call_lock,
        )

    @router.get("/stats")
    async def get_stt_stats(request: Request):
        """Get STT service statistics"""
        require_user_or_scope(request, "sntnl:read")
        try:
            return await _call_stt(stt_service.get_stats)
        except asyncio.TimeoutError as e:
            logger.warning("STT stats timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "STT service status timed out"},
            ) from e
        except Exception as e:
            logger.error(f"Failed to get STT stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/transcribe")
    async def transcribe_audio(request: Request, file: UploadFile = File(...)):
        """Transcribe uploaded audio file to text"""
        require_user_or_scope(request, "speech")
        try:
            browser_mode, server_available = await _call_stt(
                _server_state,
                stt_service,
            )
            if browser_mode:
                raise HTTPException(
                    status_code=503,
                    detail={"message": BROWSER_STT_SERVER_MESSAGE},
                )
            if not server_available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "STT server transcription is not available"},
                )

            audio_bytes = await read_upload_limited(file, STT_MAX_AUDIO_BYTES, "Audio file")
            if not audio_bytes:
                raise HTTPException(status_code=400, detail={"message": "Empty audio file"})

            text, engine = await _call_stt(
                _transcribe_with_engine,
                stt_service,
                audio_bytes,
            )
            if text is None:
                raise HTTPException(
                    status_code=500,
                    detail={"message": "Transcription failed"}
                )

            return {"text": text, "engine": engine}

        except asyncio.TimeoutError as e:
            logger.warning("STT transcription timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "STT transcription timed out"},
            ) from e
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Transcription error: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail={"message": f"Transcription failed: {str(e)}"}
            )

    @router.post("/vad-probe")
    async def vad_probe_audio(request: Request, file: UploadFile = File(...)):
        """Probe a short uploaded audio chunk for local speech activity."""
        require_user_or_scope(request, "speech")
        try:
            browser_mode = await _call_stt(
                lambda: bool(getattr(stt_service, "browser_mode", False))
            )
            if browser_mode:
                raise HTTPException(
                    status_code=503,
                    detail={"message": BROWSER_STT_SERVER_MESSAGE},
                )
            probe = vad_probe
            if probe is None:
                from services.stt.vad import get_vad_probe
                probe = await _call_vad(get_vad_probe)
            if not await _call_vad(lambda: probe.available):
                raise HTTPException(
                    status_code=503,
                    detail={"message": "VAD service not available"}
                )

            audio_bytes = await read_upload_limited(file, STT_MAX_AUDIO_BYTES, "Audio file")
            if not audio_bytes:
                raise HTTPException(status_code=400, detail={"message": "Empty audio file"})

            result = await _call_vad(probe.probe_audio, audio_bytes)
            return {"speech": bool(result.speech), "prob": float(result.prob)}

        except asyncio.TimeoutError as e:
            logger.warning("VAD probe timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "VAD probe timed out"},
            ) from e
        except HTTPException:
            raise
        except Exception as e:
            from services.stt.vad import VADUnavailable
            if isinstance(e, VADUnavailable):
                raise HTTPException(
                    status_code=503,
                    detail={"message": "VAD service not available"}
                )
            logger.error(f"VAD probe error: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail={"message": f"VAD probe failed: {str(e)}"}
            )

    @router.websocket("/stream")
    async def stream_audio(websocket: WebSocket):
        try:
            _authenticate_stream_websocket(websocket)
        except HTTPException:
            await websocket.close(code=1008)
            return

        await websocket.accept()
        logger.info("STT stream: client accepted")

        try:
            remote_ready = await _call_stt(
                stt_service._remote_ready,
                timeout=STT_STREAM_SETUP_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("STT stream: remote readiness check failed", exc_info=True)
            await websocket.close(code=1013)
            return
        if not remote_ready:
            logger.info("STT stream: remote not ready — closing 1013")
            await websocket.close(code=1013)
            return

        try:
            token = await _call_stt(
                stt_service._read_remote_token,
                timeout=STT_STREAM_SETUP_TIMEOUT_SECONDS,
            )
            remote_url = await _call_stt(
                stt_service._remote_url,
                timeout=STT_STREAM_SETUP_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("STT stream: remote setup failed", exc_info=True)
            await websocket.close(code=1013)
            return
        if not token:
            logger.info("STT stream: no remote token — closing 1013")
            await websocket.close(code=1013)
            return

        remote_ws = None
        try:
            async with websockets.connect(_remote_stream_url(remote_url)) as remote_ws:
                logger.info("STT stream: remote connected")
                await remote_ws.send(json.dumps({"type": "auth", "token": token}))

                client_task = asyncio.create_task(_pump_client_to_remote(websocket, remote_ws))
                remote_task = asyncio.create_task(_pump_remote_to_client(websocket, remote_ws))
                done, pending = await asyncio.wait(
                    {client_task, remote_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                for task in done:
                    try:
                        task.result()
                    except (WebSocketDisconnect, websockets.exceptions.ConnectionClosed):
                        pass

                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
        except (WebSocketDisconnect, websockets.exceptions.ConnectionClosed):
            pass
        except Exception:
            logger.warning("STT stream proxy failed", exc_info=True)
            await _close_websocket(websocket, 1013)
            return
        finally:
            if remote_ws is not None:
                try:
                    await remote_ws.close()
                except Exception:
                    pass

        await _close_websocket(websocket, 1000)

    return router
