# routes/tts_routes.py
"""
TTS API routes — multi-provider (local Kokoro, API endpoint, browser).
"""

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from src.auth_helpers import require_user_or_scope

logger = logging.getLogger(__name__)
TTS_SERVICE_CALL_TIMEOUT_SECONDS = 65.0
TTS_CACHE_CALL_TIMEOUT_SECONDS = 10.0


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
    """Run one synchronous TTS service call without blocking the loop."""

    if timeout is None:
        timeout = TTS_SERVICE_CALL_TIMEOUT_SECONDS
    state = {"started": False}

    async def _run():
        if lock is None:
            state["started"] = True
            return await asyncio.to_thread(func, *args)
        async with lock:
            state["started"] = True
            return await asyncio.to_thread(func, *args)

    task = asyncio.create_task(_run())
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
    except BaseException:
        if not state["started"]:
            task.cancel()
        task.add_done_callback(_consume_task_result)
        raise


def _server_state(tts_service) -> tuple[bool, bool]:
    """Read provider readiness in one worker-thread settings snapshot."""

    browser_mode = bool(getattr(tts_service, "browser_mode", False))
    if browser_mode:
        return True, False
    server_available = getattr(tts_service, "server_available", None)
    if server_available is None:
        server_available = getattr(tts_service, "available", False)
    return False, bool(server_available)

class TTSRequest(BaseModel):
    text: str
    format: str = "audio"  # "audio" or "base64"

def setup_tts_routes(tts_service):
    """Setup TTS routes with the provided TTS service"""
    router = APIRouter(prefix="/api/tts", tags=["tts"])
    service_call_lock = asyncio.Lock()

    async def _call_tts(func, *args, timeout: float | None = None):
        return await _call_sync(
            func,
            *args,
            timeout=timeout,
            lock=service_call_lock,
        )

    @router.get("/stats")
    async def get_tts_stats(request: Request):
        """Get TTS service statistics"""
        require_user_or_scope(request, "sntnl:read")
        try:
            return await _call_tts(tts_service.get_stats)
        except asyncio.TimeoutError as e:
            logger.warning("TTS stats timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "TTS service status timed out"},
            ) from e
        except Exception as e:
            logger.error(f"Failed to get TTS stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/synthesize")
    async def synthesize_speech(http_request: Request, request: TTSRequest):
        """Synthesize speech from text"""
        require_user_or_scope(http_request, "speech")
        try:
            browser_mode, server_available = await _call_tts(
                _server_state,
                tts_service,
            )
            if browser_mode:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "message": (
                            "Browser TTS runs in a Web Speech-capable client; "
                            "the server synthesis endpoint is unavailable"
                        )
                    },
                )

            if not server_available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "Server TTS service not available"}
                )
            
            if request.format == "base64":
                audio_b64 = await _call_tts(
                    tts_service.synthesize_to_base64,
                    request.text,
                )
                if not audio_b64:
                    raise HTTPException(
                        status_code=500,
                        detail={"message": "Synthesis failed"}
                    )
                return {"audio": audio_b64}
            
            else:  # audio format
                audio_data = await _call_tts(tts_service.synthesize, request.text)
                if not audio_data:
                    raise HTTPException(
                        status_code=500,
                        detail={"message": "Synthesis failed"}
                    )
                
                # Detect format from magic bytes (MP3: ID3 tag or sync word ff e0+)
                is_mp3 = audio_data[:3] == b'ID3' or (len(audio_data) >= 2 and audio_data[0] == 0xff and (audio_data[1] & 0xe0) == 0xe0)
                mime = "audio/mpeg" if is_mp3 else "audio/wav"
                return Response(
                    content=audio_data,
                    media_type=mime,
                    headers={
                        "Content-Disposition": "inline; filename=speech.mp3" if "mpeg" in mime else "inline; filename=speech.wav"
                    }
                )
        
        except asyncio.TimeoutError as e:
            logger.warning("TTS synthesis timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "TTS synthesis timed out"},
            ) from e
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Synthesis error: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail={"message": f"Synthesis failed: {str(e)}"}
            )

    @router.post("/clear-cache")
    async def clear_tts_cache(request: Request):
        """Clear the global TTS cache — admin only (shared across users)."""
        from core.middleware import require_admin
        require_admin(request)
        try:
            await _call_tts(
                tts_service.clear_cache,
                timeout=TTS_CACHE_CALL_TIMEOUT_SECONDS,
            )
            return {"success": True, "message": "Cache cleared"}
        except asyncio.TimeoutError as e:
            logger.warning("TTS cache clear timed out")
            raise HTTPException(
                status_code=504,
                detail={"message": "TTS cache clear timed out"},
            ) from e
        except Exception as e:
            logger.error(f"Failed to clear cache: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    return router
