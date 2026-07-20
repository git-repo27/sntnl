"""Isolated git worktrees for S.N.T.N.L CODE agent runs."""

from __future__ import annotations

import asyncio
import os
import re
from typing import Optional

from core.constants import DATA_DIR
from services.workspace import (
    GIT_TIMEOUT_S,
    WorkspaceError,
    _safe_change_path,
    git_apply,
    git_changes,
    is_git_root,
)
from services.workspace.checkpoints import _RUN_ID_RE


_ROOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _validate_ids(root_id: object, run_id: object) -> tuple[str, str]:
    if not isinstance(root_id, str) or _ROOT_ID_RE.fullmatch(root_id) is None:
        raise WorkspaceError("invalid workspace root_id")
    if not isinstance(run_id, str) or _RUN_ID_RE.fullmatch(run_id) is None:
        raise WorkspaceError("invalid worktree run_id")
    return root_id, run_id


def _worktrees_root() -> str:
    return os.path.join(DATA_DIR, "worktrees")


def worktree_dir(root_id: str, run_id: str) -> str:
    """Return the data-dir location for a validated root/run pair."""
    safe_root_id, safe_run_id = _validate_ids(root_id, run_id)
    return os.path.join(_worktrees_root(), safe_root_id, safe_run_id)


def _confined_path(path: str) -> str:
    """Resolve a worktree path and prove it stays in the managed directory."""
    base = os.path.realpath(_worktrees_root())
    resolved = os.path.realpath(path)
    try:
        contained = os.path.commonpath([resolved, base]) == base
    except ValueError:
        contained = False
    if not contained or resolved == base:
        raise WorkspaceError("worktree path is outside the managed directory")
    return resolved


async def _git(
    root_path: str,
    *args: str,
    stdin: Optional[bytes] = None,
) -> tuple[int, str, str]:
    """Run git with the workspace service's timeout and pathspec defenses."""
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        root_path,
        "-c",
        "core.quotepath=false",
        *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "GIT_LITERAL_PATHSPECS": "1"},
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(input=stdin), timeout=GIT_TIMEOUT_S
        )
    except asyncio.TimeoutError:
        proc.kill()
        raise WorkspaceError("git timed out")
    return (
        proc.returncode or 0,
        out.decode("utf-8", errors="replace"),
        err.decode("utf-8", errors="replace"),
    )


async def _is_registered(root_path: str, path: str) -> bool:
    code, out, err = await _git(root_path, "worktree", "list", "--porcelain")
    if code != 0:
        raise WorkspaceError(f"git worktree list failed: {err.strip()[:200]}")
    expected = os.path.normcase(os.path.realpath(path))
    for line in out.splitlines():
        if not line.startswith("worktree "):
            continue
        listed = line[len("worktree ") :]
        if os.path.normcase(os.path.realpath(listed)) == expected:
            return True
    return False


async def _require_worktree(root_path: str, root_id: str, run_id: str) -> str:
    path = _confined_path(worktree_dir(root_id, run_id))
    if not os.path.isdir(path):
        raise WorkspaceError("worktree not found")
    if not await _is_registered(root_path, path):
        raise WorkspaceError("worktree is not registered")
    return path


async def create(root_path: str, root_id: str, run_id: str) -> dict:
    """Create a detached worktree at the repository's current HEAD."""
    path = _confined_path(worktree_dir(root_id, run_id))
    if os.path.lexists(path):
        raise WorkspaceError("worktree already exists")
    if not await is_git_root(root_path):
        raise WorkspaceError("not a git repository")

    code, base, _err = await _git(root_path, "rev-parse", "--verify", "HEAD")
    if code != 0:
        raise WorkspaceError("workspace has no commits yet")

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as exc:
        raise WorkspaceError(f"cannot create worktree directory: {exc}") from exc
    code, _out, err = await _git(
        root_path, "worktree", "add", "--detach", path, "HEAD"
    )
    if code != 0:
        raise WorkspaceError(f"git worktree add failed: {err.strip()[:200]}")
    return {"path": path, "base": base.strip()}


async def changes(root_path: str, root_id: str, run_id: str) -> dict:
    """Return per-file changes from a live, registered run worktree."""
    path = await _require_worktree(root_path, root_id, run_id)
    return await git_changes(path)


def _canonical_change_path(worktree_path: str, rel: str) -> str:
    stripped = str(rel or "").strip()
    if os.path.isabs(stripped):
        raise WorkspaceError(f"invalid transfer path: {rel}")
    canonical = os.path.normpath(stripped).replace(os.sep, "/")
    if canonical == ".":
        raise WorkspaceError(f"invalid transfer path: {rel}")
    if _safe_change_path(worktree_path, canonical) is None:
        raise WorkspaceError(f"invalid transfer path: {rel}")
    return canonical


async def _patch_for_path(worktree_path: str, rel: str) -> bytes:
    code, tracked_out, err = await _git(
        worktree_path, "ls-files", "-z", "--", rel
    )
    if code != 0:
        raise WorkspaceError(f"git ls-files failed for {rel}: {err.strip()[:200]}")
    tracked = rel in tracked_out.split("\0")

    if tracked:
        code, patch, err = await _git(worktree_path, "diff", "HEAD", "--", rel)
        if code != 0:
            raise WorkspaceError(f"git diff failed for {rel}: {err.strip()[:200]}")
    else:
        resolved = _safe_change_path(worktree_path, rel)
        if resolved is None or not os.path.isfile(resolved):
            raise WorkspaceError(f"no worktree change for path: {rel}")
        code, patch, err = await _git(
            worktree_path, "diff", "--no-index", "--", "/dev/null", rel
        )
        if code not in (0, 1):
            raise WorkspaceError(f"git diff failed for {rel}: {err.strip()[:200]}")

    if not patch:
        raise WorkspaceError(f"no worktree change for path: {rel}")
    return patch.encode("utf-8")


async def transfer(
    root_path: str,
    root_id: str,
    run_id: str,
    paths: list[str],
    message: str,
) -> dict:
    """Apply selected worktree patches to the real root, then commit them."""
    worktree_path = await _require_worktree(root_path, root_id, run_id)
    if not paths:
        raise WorkspaceError("no paths to transfer")

    patches: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for requested in paths:
        rel = _canonical_change_path(worktree_path, requested)
        if _safe_change_path(root_path, rel) is None:
            raise WorkspaceError(f"invalid transfer path: {requested}")
        if rel in seen:
            continue
        seen.add(rel)
        patches.append((rel, await _patch_for_path(worktree_path, rel)))

    applied: list[str] = []
    for rel, patch in patches:
        code, _out, err = await _git(
            root_path, "apply", "--whitespace=nowarn", stdin=patch
        )
        if code != 0:
            detail = err.strip()[:200] or "git apply failed"
            applied_text = ", ".join(applied) if applied else "none"
            raise WorkspaceError(
                f"transfer failed; applied: {applied_text}; failed: {rel}: {detail}"
            )
        applied.append(rel)

    return await git_apply(root_path, message, applied)


async def remove(root_path: str, root_id: str, run_id: str) -> dict:
    """Force-remove one managed worktree and prune its repository metadata."""
    path = _confined_path(worktree_dir(root_id, run_id))
    if not os.path.isdir(path):
        await _git(root_path, "worktree", "prune")
        return {"removed": False}

    code, _out, err = await _git(root_path, "worktree", "remove", "--force", path)
    if code != 0:
        raise WorkspaceError(f"git worktree remove failed: {err.strip()[:200]}")
    code, _out, err = await _git(root_path, "worktree", "prune")
    if code != 0:
        raise WorkspaceError(f"git worktree prune failed: {err.strip()[:200]}")
    return {"removed": True}


async def list_for_root(root_path: str, root_id: str) -> list[dict]:
    """List managed run directories for one workspace root."""
    del root_path
    if not isinstance(root_id, str) or _ROOT_ID_RE.fullmatch(root_id) is None:
        raise WorkspaceError("invalid workspace root_id")
    root_dir = _confined_path(os.path.join(_worktrees_root(), root_id))
    if not os.path.isdir(root_dir):
        return []

    rows = []
    for run_id in sorted(os.listdir(root_dir), key=str.casefold):
        if _RUN_ID_RE.fullmatch(run_id) is None:
            continue
        path = os.path.join(root_dir, run_id)
        if os.path.isdir(path):
            rows.append({"run_id": run_id, "path": path})
    return rows
