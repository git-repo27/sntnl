"""Security audit 2026-07-13 P2-2 — generated-image ownership must fail closed.

serve_generated_image wrapped its DB ownership lookup in a broad except that
logged and then SERVED the file anyway, so any DB hiccup let one authenticated
user read another user's image bytes (filenames are guessable content hashes).

Fix contract: ownership verification lives in a fail-closed helper —
an exception or unverifiable owner means NO access — and the app.py route
uses it to return 404.
"""

import ast
from pathlib import Path
from types import SimpleNamespace

_APP = Path(__file__).resolve().parent.parent / "app.py"


def _fake_session_factory(row=None, raise_on_query=False):
    class _Query:
        def filter(self, *a, **k):
            return self

        def first(self):
            if raise_on_query:
                raise RuntimeError("db exploded")
            return row

    class _DB:
        def query(self, *a, **k):
            return _Query()

        def close(self):
            pass

    return _DB


def _allowed(user, **kwargs):
    from src.media_security import generated_image_access_allowed

    return generated_image_access_allowed(
        "abc123def456.png",
        user,
        session_factory=_fake_session_factory(**kwargs),
        gallery_model=SimpleNamespace(filename="ignored"),
    )


def test_db_error_denies_access():
    assert _allowed("alice", raise_on_query=True) is False


def test_foreign_owner_denies_access():
    assert _allowed("alice", row=SimpleNamespace(owner="bob")) is False


def test_own_image_allowed():
    assert _allowed("alice", row=SimpleNamespace(owner="alice")) is True


def test_unimported_image_without_row_allowed():
    assert _allowed("alice", row=None) is True


def test_legacy_shared_row_allowed():
    assert _allowed("alice", row=SimpleNamespace(owner=None)) is True


def test_app_route_uses_fail_closed_helper():
    source = _APP.read_text(encoding="utf-8")
    tree = ast.parse(source)
    route = next(
        (n for n in ast.walk(tree)
         if isinstance(n, ast.AsyncFunctionDef) and n.name == "serve_generated_image"),
        None,
    )
    assert route is not None, "serve_generated_image route not found"
    segment = ast.get_source_segment(source, route)
    assert "generated_image_access_allowed" in segment, (
        "serve_generated_image must delegate ownership to the fail-closed helper"
    )
