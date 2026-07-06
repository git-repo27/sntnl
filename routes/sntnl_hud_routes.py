from fastapi import APIRouter, Request

from core.constants import BASE_DIR
from src.app_helpers import abs_join, serve_html_with_nonce


def setup_sntnl_hud_routes() -> APIRouter:
    router = APIRouter(tags=["sntnl"])

    @router.get("/sntnl")
    async def serve_sntnl_hud(request: Request):
        return serve_html_with_nonce(request, abs_join(BASE_DIR, "static/sntnl/sntnl.html"))

    return router
