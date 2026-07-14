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

    @router.get("/stats")
    async def get_stt_stats(request: Request):
        """Get STT service statistics"""
        require_user_or_scope(request, "sntnl:read")
        try:
            return stt_service.get_stats()
        except Exception as e:
            logger.error(f"Failed to get STT stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/transcribe")
    async def transcribe_audio(request: Request, file: UploadFile = File(...)):
        """Transcribe uploaded audio file to text"""
        require_user_or_scope(request, "speech")
        try:
            if getattr(stt_service, "browser_mode", False):
                raise HTTPException(
                    status_code=503,
                    detail={"message": BROWSER_STT_SERVER_MESSAGE},
                )
            server_available = getattr(stt_service, "server_available", None)
            if server_available is None:
                server_available = getattr(stt_service, "available", False)
            if not server_available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "STT server transcription is not available"},
                )

            audio_bytes = await read_upload_limited(file, STT_MAX_AUDIO_BYTES, "Audio file")
            if not audio_bytes:
                raise HTTPException(status_code=400, detail={"message": "Empty audio file"})

            text = stt_service.transcribe(audio_bytes)
            if text is None:
                raise HTTPException(
                    status_code=500,
                    detail={"message": "Transcription failed"}
                )

            return {"text": text, "engine": stt_service.last_engine}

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
            if getattr(stt_service, "browser_mode", False):
                raise HTTPException(
                    status_code=503,
                    detail={"message": BROWSER_STT_SERVER_MESSAGE},
                )
            probe = vad_probe
            if probe is None:
                from services.stt.vad import get_vad_probe
                probe = get_vad_probe()
            if not probe.available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "VAD service not available"}
                )

            audio_bytes = await read_upload_limited(file, STT_MAX_AUDIO_BYTES, "Audio file")
            if not audio_bytes:
                raise HTTPException(status_code=400, detail={"message": "Empty audio file"})

            result = probe.probe_audio(audio_bytes)
            return {"speech": bool(result.speech), "prob": float(result.prob)}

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

        if not stt_service._remote_ready():
            logger.info("STT stream: remote not ready — closing 1013")
            await websocket.close(code=1013)
            return

        token = stt_service._read_remote_token()
        if not token:
            logger.info("STT stream: no remote token — closing 1013")
            await websocket.close(code=1013)
            return

        remote_ws = None
        try:
            async with websockets.connect(_remote_stream_url(stt_service._remote_url())) as remote_ws:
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
