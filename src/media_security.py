"""Fail-closed access checks for user media (2026-07-13 audit P2-2)."""

import logging

logger = logging.getLogger(__name__)


def generated_image_access_allowed(filename, user, *, session_factory, gallery_model) -> bool:
    """Ownership check for /api/generated-image/{filename}, fail-closed.

    Generated-image filenames are guessable content hashes, so the gallery
    row is the only ownership boundary between users. Any error while
    verifying it must DENY access — serving on error would let a DB hiccup
    leak another user's image bytes.

    Allowed: no gallery row yet (generated-but-not-imported), a legacy
    null-owner shared row, or a row owned by ``user``.
    """
    try:
        db = session_factory()
        try:
            row = db.query(gallery_model).filter(gallery_model.filename == filename).first()
        finally:
            db.close()
    except Exception:
        logger.warning(
            "Image ownership verification failed for %r — denying access", filename,
            exc_info=True,
        )
        return False
    if row is None:
        return True
    if not row.owner:
        return True
    return row.owner == user
