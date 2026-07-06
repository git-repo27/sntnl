"""Anthropic (Claude) subscription setup routes.

Unlike the ChatGPT device flow, this reuses the Claude login already on the host,
so there is no browser step: ``/device/start`` provisions synchronously and
``/device/poll`` reports the result. This keeps the existing front-end
device-flow runner (providerDeviceFlow.js) working unchanged.
"""

import json
import logging
import uuid
from typing import Dict, Optional

from fastapi import Request

from core.database import ModelEndpoint, ProviderAuthSession, SessionLocal, utcnow_naive
from routes.device_flow import (
    DeviceFlowPoll,
    DeviceFlowStart,
    PendingDeviceFlowStore,
    create_device_flow_router,
)
from src import anthropic_subscription
from src.auth_helpers import get_current_user

logger = logging.getLogger(__name__)

_DEVICE_FLOW_STORE = PendingDeviceFlowStore()


def _provision_endpoint(owner: Optional[str]) -> Dict:
    """Connect the local Claude login: verify, discover models, upsert rows."""
    access_token = anthropic_subscription.resolve_access_token()  # raises if unusable
    base = anthropic_subscription.DEFAULT_ANTHROPIC_SUBSCRIPTION_BASE_URL
    models = anthropic_subscription.fetch_available_models(access_token)
    if not models:
        raise anthropic_subscription.AnthropicSubscriptionError(
            "Connected to your Claude account, but no models were discovered."
        )

    db = SessionLocal()
    try:
        auth = (
            db.query(ProviderAuthSession)
            .filter(
                ProviderAuthSession.provider == anthropic_subscription.ANTHROPIC_SUBSCRIPTION_PROVIDER,
                ProviderAuthSession.owner == owner,
            )
            .first()
        )
        if auth is None:
            auth = ProviderAuthSession(
                id=str(uuid.uuid4())[:8],
                provider=anthropic_subscription.ANTHROPIC_SUBSCRIPTION_PROVIDER,
                owner=owner,
                label="Anthropic",
                base_url=base,
                auth_mode=anthropic_subscription.ANTHROPIC_SUBSCRIPTION_PROVIDER,
            )
            db.add(auth)
        # Tokens are resolved live per request — never persisted on the row.
        auth.base_url = base
        auth.access_token = None
        auth.refresh_token = None
        auth.last_refresh = utcnow_naive()
        auth.auth_mode = anthropic_subscription.ANTHROPIC_SUBSCRIPTION_PROVIDER
        db.flush()

        ep = (
            db.query(ModelEndpoint)
            .filter(
                ModelEndpoint.base_url == base,
                ModelEndpoint.provider_auth_id == auth.id,
                ModelEndpoint.owner == owner,
            )
            .first()
        )
        if ep is None:
            ep = ModelEndpoint(
                id=str(uuid.uuid4())[:8],
                name="Anthropic",
                base_url=base,
                model_type="llm",
                endpoint_kind="api",
                owner=owner,
            )
            db.add(ep)
        ep.name = "Anthropic"
        ep.base_url = base
        ep.api_key = None
        ep.provider_auth_id = auth.id
        ep.is_enabled = True
        ep.model_type = "llm"
        ep.endpoint_kind = "api"
        ep.model_refresh_mode = "manual"
        ep.cached_models = json.dumps(models)
        db.commit()
        result = {"id": ep.id, "name": ep.name, "base_url": ep.base_url, "models": models}
    finally:
        db.close()

    try:
        from routes.model_routes import _invalidate_models_cache
        _invalidate_models_cache()
    except Exception:
        pass
    return result


def _start_anthropic_flow(request: Request, _form) -> DeviceFlowStart:
    owner = get_current_user(request) or None
    try:
        result = _provision_endpoint(owner)
    except Exception as exc:
        logger.info("Anthropic subscription connect failed: %s", exc)
        raise anthropic_subscription.to_http_exception(exc)
    # No browser step — return no verification_uri; the first poll authorizes.
    return DeviceFlowStart(pending={"result": result}, response={}, interval=1, expires_in=120)


def _poll_anthropic_flow(_request: Request, pending: Dict) -> DeviceFlowPoll:
    return DeviceFlowPoll.authorized(pending.get("result") or {})


def setup_anthropic_subscription_routes():
    return create_device_flow_router(
        prefix="/api/anthropic-subscription",
        tags=["anthropic-subscription"],
        store=_DEVICE_FLOW_STORE,
        start_flow=_start_anthropic_flow,
        poll_flow=_poll_anthropic_flow,
    )
