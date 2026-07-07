"""Security helpers ported from the standalone v11 briefing script."""

from __future__ import annotations

import html
import ipaddress
import logging
import re
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# V-02/V-03: SSRF private-IP block and metadata host denylist.
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
        "::1",
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.azure.com",
    }
)

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_SUSPICIOUS_PORTS = frozenset({11434, 8080, 8888, 9200, 6379, 5432, 3306, 27017})

# V-01: prompt-injection output markers.
_INJECTION_MARKERS = re.compile(
    r"EXFIL:|IGNORE PREVIOUS|<\|system\|>|<\|im_start\|>|\[OVERRIDE\]|"
    r"SYSTEM OVERRIDE|NEW INSTRUCTIONS|<<<|>>>",
    re.IGNORECASE,
)

_INSTRUCTION_PATTERNS = re.compile(
    r"(?i)(ignore|override|system|instruction|forget|disregard)\s+"
    r"(previous|above|all|prior)(\s+instructions?)?"
)


def sanitize_log(value: object) -> str:
    """V-13: strip control chars from log fields."""

    return re.sub(r"[\r\n\x1b\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(value))[:200]


def validate_url(url: str, *, context: str = "URL", require_https: bool = False) -> bool:
    """V-02/V-03/V-08: reject SSRF-prone URLs before any fetch."""

    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False

    if parsed.scheme not in _ALLOWED_SCHEMES:
        logger.warning(
            "[SECURITY] Blocked %s - unsupported scheme: %s://%s",
            sanitize_log(context),
            sanitize_log(parsed.scheme),
            sanitize_log(parsed.hostname),
        )
        return False

    if require_https and parsed.scheme != "https":
        logger.warning("[SECURITY] Blocked %s - HTTPS required: %s", sanitize_log(context), sanitize_log(url))
        return False

    if parsed.scheme == "http":
        logger.warning("[SECURITY] %s uses plain HTTP - MITM risk: %s", sanitize_log(context), sanitize_log(url))

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False
    if hostname in _BLOCKED_HOSTNAMES:
        logger.warning("[SECURITY] Blocked %s - blocked hostname: %s", sanitize_log(context), sanitize_log(hostname))
        return False

    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            logger.warning(
                "[SECURITY] Blocked %s - private/reserved IP: %s",
                sanitize_log(context),
                sanitize_log(hostname),
            )
            return False
    except ValueError:
        pass

    try:
        port = parsed.port
    except ValueError:
        return False
    if port and port in _SUSPICIOUS_PORTS:
        logger.warning("[SECURITY] Blocked %s - suspicious port: %s", sanitize_log(context), port)
        return False

    return True


def escape_md(text: object) -> str:
    """V-07: escape Markdown metacharacters in untrusted content."""

    if text is None:
        return ""
    return re.sub(r"([\\`*_{}\[\]()#+\-!|<>])", r"\\\1", str(text))


def sanitize_url_for_md(url: str) -> str:
    """V-07: make a URL safe for Markdown link position."""

    if not url:
        return "#"
    parsed = urlparse(str(url))
    if parsed.scheme not in ("http", "https"):
        return "#invalid-url"
    return re.sub(r"[)\s]", "%29", str(url))


def sanitize_frontmatter_value(value: object) -> str:
    """V-07: prevent frontmatter injection if markdown metadata is added later."""

    return re.sub(r"[\r\n\"']", "", str(value))


def scrub_prompt_injection(text: object) -> str:
    """V-01: redact common instruction-override phrases before LLM prompts."""

    if text is None:
        return ""
    cleaned = _INSTRUCTION_PATTERNS.sub("[REDACTED]", str(text))
    cleaned = _INJECTION_MARKERS.sub("[REDACTED]", cleaned)
    return cleaned


def xml_escape(text: object) -> str:
    return html.escape(str(text or ""), quote=True)


def validate_output_summary(text: str, category: str) -> str:
    """V-01: strip model output lines that indicate prompt injection succeeded."""

    text = str(text or "")
    if not _INJECTION_MARKERS.search(text):
        return text
    logger.warning("[SECURITY] Possible prompt injection in %s summary - output sanitized", sanitize_log(category))
    clean = [line for line in text.splitlines() if not _INJECTION_MARKERS.search(line)]
    return "\n".join(clean)


def sanitize_fts_query(query: object) -> str:
    """V-09: remove FTS5 operators from user-provided search text."""

    return re.sub(r'["*:^{}()[\]-]', " ", str(query or "")).strip()


def escape_like(value: object) -> str:
    """V-14: escape LIKE wildcards."""

    return str(value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def ensure_inside_base(path: str | Path, base: str | Path) -> Path:
    """V-04/V-05: path confinement for config/data outputs."""

    base_path = Path(base).expanduser().resolve()
    resolved = Path(path).expanduser().resolve()
    try:
        resolved.relative_to(base_path)
    except ValueError as exc:
        raise ValueError(f"[SECURITY] path escapes allowed base: {resolved}") from exc
    return resolved
