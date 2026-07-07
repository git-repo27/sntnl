# routes/stt_routes.py
"""STT API routes — multi-provider (local Whisper, API endpoint, browser)."""

from fastapi import APIRouter, HTTPException, Request, UploadFile, File
import logging

from src.upload_limits import read_upload_limited, STT_MAX_AUDIO_BYTES
from src.auth_helpers import require_user_or_scope

logger = logging.getLogger(__name__)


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
    async def transcribe_audio(file: UploadFile = File(...)):
        """Transcribe uploaded audio file to text"""
        try:
            if not stt_service.available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "STT service not available or set to browser mode"}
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
    async def vad_probe_audio(file: UploadFile = File(...)):
        """Probe a short uploaded audio chunk for local speech activity."""
        try:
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

    return router
