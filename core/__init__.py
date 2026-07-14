# core/__init__.py
"""
Chat Core — the essential chat experience.

This package contains only what's needed for:
- Streaming LLM responses
- Session management
- Model routing
- Authentication
"""

from importlib import import_module

__all__ = [
    # LLM
    "llm_call",
    "llm_call_async",
    "stream_llm",
    "list_model_ids",
    "normalize_model_id",
    "LLMConfig",
    # Auth
    "AuthManager",
    # Middleware
    "SecurityHeadersMiddleware",
    # Exceptions
    "SessionNotFoundError",
    "InvalidFileUploadError",
    "LLMServiceError",
    "WebSearchError",
    # Models
    "Session",
    "ChatMessage",
    "SessionManager",
]


_LAZY_EXPORTS = {
    "llm_call": ("src.llm_core", "llm_call"),
    "llm_call_async": ("src.llm_core", "llm_call_async"),
    "stream_llm": ("src.llm_core", "stream_llm"),
    "list_model_ids": ("src.llm_core", "list_model_ids"),
    "normalize_model_id": ("src.llm_core", "normalize_model_id"),
    "LLMConfig": ("src.llm_core", "LLMConfig"),
    "AuthManager": ("core.auth", "AuthManager"),
    "SecurityHeadersMiddleware": ("core.middleware", "SecurityHeadersMiddleware"),
    "SessionNotFoundError": ("core.exceptions", "SessionNotFoundError"),
    "InvalidFileUploadError": ("core.exceptions", "InvalidFileUploadError"),
    "LLMServiceError": ("core.exceptions", "LLMServiceError"),
    "WebSearchError": ("core.exceptions", "WebSearchError"),
    "Session": ("core.models", "Session"),
    "ChatMessage": ("core.models", "ChatMessage"),
    "SessionManager": ("core.session_manager", "SessionManager"),
}

_LAZY_SUBMODULES = {
    "atomic_io": "core.atomic_io",
    "auth": "core.auth",
    "constants": "core.constants",
    "database": "core.database",
    "exceptions": "core.exceptions",
    "log_safety": "core.log_safety",
    "middleware": "core.middleware",
    "models": "core.models",
    "platform_compat": "core.platform_compat",
    "session_manager": "core.session_manager",
}


def __getattr__(name):
    """Resolve the historical public surface without eager package imports."""
    target = _LAZY_EXPORTS.get(name)
    if target:
        module_name, attribute = target
        value = getattr(import_module(module_name), attribute)
        globals()[name] = value
        return value

    module_name = _LAZY_SUBMODULES.get(name)
    if module_name:
        value = import_module(module_name)
        globals()[name] = value
        return value

    # ``core`` historically exposed constants via ``from .constants import *``.
    # Keep explicit imports such as ``from core import BASE_DIR`` compatible,
    # while loading the constants module only when that attribute is requested.
    constants = import_module("core.constants")
    if hasattr(constants, name):
        value = getattr(constants, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    constants = import_module("core.constants")
    return sorted(set(globals()) | set(__all__) | set(dir(constants)))
