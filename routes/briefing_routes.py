"""Routes for the hardened RSS briefing pipeline."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request

from core.middleware import require_admin
from services.briefing import config, runner
from src.auth_helpers import require_user_or_scope


def setup_briefing_routes() -> APIRouter:
    router = APIRouter(tags=["briefing"])

    @router.post("/api/briefing/run")
    async def run_briefing(request: Request):
        user = require_user_or_scope(request, "sntnl:brief")
        try:
            return await runner.start_run(user=user)
        except runner.BriefingBusyError as exc:
            raise HTTPException(status_code=409, detail=f"{exc}; progress: {runner.status()}") from exc

    @router.get("/api/briefing/status")
    async def briefing_status(request: Request):
        require_user_or_scope(request, "sntnl:brief")
        return runner.status()

    @router.get("/api/briefing/latest")
    async def briefing_latest(request: Request):
        require_user_or_scope(request, "sntnl:brief")
        latest = runner.latest_brief()
        if not latest:
            raise HTTPException(status_code=404, detail="No briefing has been published")
        return latest

    @router.get("/api/briefing/briefs")
    async def briefing_history(request: Request, limit: int = Query(10, ge=1, le=50)):
        require_user_or_scope(request, "sntnl:brief")
        return {"briefs": runner.brief_history(limit=limit)}

    @router.get("/api/briefing/config")
    async def get_briefing_config(request: Request):
        require_user_or_scope(request, "sntnl:brief")
        return config.load_config()

    @router.put("/api/briefing/config")
    async def put_briefing_config(request: Request, payload: Dict[str, Any]):
        require_admin(request)
        try:
            return config.save_config(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
