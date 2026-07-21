"""S.N.T.N.L CODE workspace (sub-project G).

Server-side file surface for the HUD code panel: operator-named workspace
roots, directory listing, file read/save, and git-backed diff/apply/revert
for agent-edit review. Every path is confined with the same resolver +
sensitive-path deny-list the agent file tools use.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

from src.tool_execution import _resolve_tool_path_in_workspace, vet_workspace

logger = logging.getLogger(__name__)

MAX_READ_BYTES = 512 * 1024
MAX_WRITE_BYTES = 1024 * 1024
MAX_TREE_ENTRIES = 500
MAX_DIFF_BYTES = 256 * 1024
GIT_TIMEOUT_S = 20

# Directories that make tree listings useless noise. Never descended into,
# still visible as collapsed entries.
_HEAVY_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", ".gradle"}


class WorkspaceError(RuntimeError):
    """Operator-visible workspace failure."""


def list_roots() -> Dict[str, Dict[str, Any]]:
    """Named workspace roots from settings `sntnl_workspace_roots`.

    Each entry re-vetted on every call (vet_workspace rejects
    non-directories and sensitive roots), so a bad settings edit or a
    deleted directory drops out instead of erroring the panel.
    """
    from src.settings import load_settings

    raw = load_settings().get("sntnl_workspace_roots", [])
    roots: Dict[str, Dict[str, Any]] = {}
    if not isinstance(raw, list):
        return roots
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        root_id = str(entry.get("id") or "").strip()
        path = str(entry.get("path") or "").strip()
        if not root_id or not path:
            continue
        vetted = vet_workspace(path)
        if not vetted:
            logger.warning("Skipping invalid sntnl_workspace_roots entry %r", root_id)
            continue
        roots[root_id] = {
            "id": root_id,
            "label": str(entry.get("label") or root_id).strip() or root_id,
            "path": vetted,
        }
    return roots


def resolve_in_root(root_path: str, rel_path: str) -> str:
    """Confine rel_path inside root_path (raises ValueError on escape)."""
    return _resolve_tool_path_in_workspace(root_path, rel_path or ".")


def list_dir(root_path: str, rel_path: str = "") -> List[Dict[str, Any]]:
    resolved = resolve_in_root(root_path, rel_path or ".")
    if not os.path.isdir(resolved):
        raise WorkspaceError("not a directory")
    entries: List[Dict[str, Any]] = []
    try:
        names = sorted(os.listdir(resolved), key=str.casefold)
    except OSError as exc:
        raise WorkspaceError(f"cannot list directory: {exc}") from exc
    for name in names[:MAX_TREE_ENTRIES]:
        full = os.path.join(resolved, name)
        rel = os.path.relpath(full, root_path)
        try:
            is_dir = os.path.isdir(full) and not os.path.islink(full)
            size = 0 if is_dir else os.path.getsize(full)
        except OSError:
            continue
        entries.append(
            {
                "name": name,
                "path": rel,
                "type": "dir" if is_dir else "file",
                "size": size,
                "heavy": is_dir and name in _HEAVY_DIRS,
            }
        )
    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].casefold()))
    return entries


MAX_FLAT_FILES = 8000
MAX_SEARCH_MATCHES = 200
MAX_SEARCH_FILE_BYTES = 512 * 1024
MAX_SEARCH_TOTAL_BYTES = 64 * 1024 * 1024


def _walk_files(root_path: str):
    """Bounded repo walk: heavy dirs pruned, symlinked dirs skipped."""
    count = 0
    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _HEAVY_DIRS and not os.path.islink(os.path.join(dirpath, d))
        )
        for name in sorted(filenames, key=str.casefold):
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            yield os.path.relpath(full, root_path)
            count += 1
            if count >= MAX_FLAT_FILES:
                return


def flat_file_list(root_path: str) -> Dict[str, Any]:
    """Every file path under the root (for quick-open fuzzy matching)."""
    files = list(_walk_files(root_path))
    return {"files": files, "truncated": len(files) >= MAX_FLAT_FILES}


def search_content(root_path: str, query: str) -> Dict[str, Any]:
    """Literal case-insensitive content search, bounded and binary-safe."""
    needle = query.lower()
    matches: List[Dict[str, Any]] = []
    scanned = 0
    scanned_bytes = 0
    truncated = False
    for rel in _walk_files(root_path):
        scanned += 1
        full = os.path.join(root_path, rel)
        try:
            size = os.path.getsize(full)
            if size > MAX_SEARCH_FILE_BYTES:
                continue
            # Total-I/O bound: a giant root can't turn one request into
            # gigabytes of reads.
            if scanned_bytes + size > MAX_SEARCH_TOTAL_BYTES:
                truncated = True
                break
            scanned_bytes += size
            with open(full, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", errors="replace")
        if needle not in text.lower():
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                matches.append({"path": rel, "line": lineno, "text": line.strip()[:200]})
                if len(matches) >= MAX_SEARCH_MATCHES:
                    truncated = True
                    break
        if truncated:
            break
    return {"matches": matches, "truncated": truncated, "scanned": scanned}


def dir_entry_total(root_path: str, rel_path: str = "") -> int:
    """Total names in a directory (for honest truncation labels when the
    listing itself is capped at MAX_TREE_ENTRIES)."""
    resolved = resolve_in_root(root_path, rel_path)
    try:
        return len(os.listdir(resolved))
    except OSError:
        return 0


def read_file(root_path: str, rel_path: str) -> Dict[str, Any]:
    resolved = resolve_in_root(root_path, rel_path)
    if not os.path.isfile(resolved):
        raise WorkspaceError("not a file")
    size = os.path.getsize(resolved)
    with open(resolved, "rb") as fh:
        raw = fh.read(MAX_READ_BYTES)
    if b"\x00" in raw[:8192]:
        return {"path": rel_path, "binary": True, "size": size, "content": ""}
    return {
        "path": rel_path,
        "binary": False,
        "size": size,
        "truncated": size > MAX_READ_BYTES,
        "content": raw.decode("utf-8", errors="replace"),
    }


def write_file(root_path: str, rel_path: str, content: str) -> Dict[str, Any]:
    resolved = resolve_in_root(root_path, rel_path)
    payload = str(content).encode("utf-8")
    if len(payload) > MAX_WRITE_BYTES:
        raise WorkspaceError("file too large to save")
    if os.path.isdir(resolved):
        raise WorkspaceError("path is a directory")
    parent = os.path.dirname(resolved)
    if not os.path.isdir(parent):
        raise WorkspaceError("parent directory does not exist")
    with open(resolved, "wb") as fh:
        fh.write(payload)
    return {"path": rel_path, "size": len(payload)}


async def _git(
    root_path: str,
    *args: str,
    env: Optional[Dict[str, str]] = None,
) -> tuple[int, str, str]:
    # GIT_LITERAL_PATHSPECS=1: every path arg is taken verbatim — no glob or
    # pathspec-magic expansion — so a filename can never widen the file set
    # git acts on (defence-in-depth behind _safe_change_path).
    git_env = {**os.environ, **(env or {}), "GIT_LITERAL_PATHSPECS": "1"}
    proc = await asyncio.create_subprocess_exec(
        "git", "-C", root_path, "-c", "core.quotepath=false", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=git_env,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=GIT_TIMEOUT_S)
    except asyncio.TimeoutError:
        proc.kill()
        raise WorkspaceError("git timed out")
    return proc.returncode or 0, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")


async def is_git_root(root_path: str) -> bool:
    code, out, _ = await _git(root_path, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


_GLOB_CHARS = set("*?[]")


def _safe_change_path(root_path: str, rel: str) -> Optional[str]:
    """Vet a path before it reaches a git argv (belt + braces).

    Besides filesystem confinement, reject anything that would make git act
    on files beyond the single reviewed one:
      - pathspec magic (':(top)', ':/*', …) or options ('-…');
      - glob metacharacters ('*', '?', '[', ']') — these pass realpath
        containment as literal names but git expands them across the tree;
      - the workspace root itself ('.' / a path resolving to the root) —
        'git add -- .' / 'checkout -- .' would stage/discard the WHOLE repo,
        defeating the per-file review scope.
    Callers also run git with GIT_LITERAL_PATHSPECS=1 as a second layer.
    """
    stripped = str(rel or "").strip()
    if not stripped or stripped.startswith((":", "-")):
        logger.warning("Rejecting unsafe git pathspec: %r", rel)
        return None
    if any(ch in _GLOB_CHARS for ch in stripped):
        logger.warning("Rejecting glob-shaped git path: %r", rel)
        return None
    try:
        resolved = resolve_in_root(root_path, stripped)
    except ValueError:
        logger.warning("Skipping git path outside root: %r", rel)
        return None
    if os.path.realpath(resolved) == os.path.realpath(root_path):
        logger.warning("Rejecting workspace-root git path: %r", rel)
        return None
    return resolved


async def git_changes(root_path: str) -> Dict[str, Any]:
    """Working-tree changes as per-file diffs (tracked + untracked)."""
    if not await is_git_root(root_path):
        return {"git": False, "files": []}

    code, out, err = await _git(root_path, "status", "--porcelain")
    if code != 0:
        raise WorkspaceError(f"git status failed: {err.strip()[:200]}")

    files: List[Dict[str, Any]] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        status = line[:2]
        rel = line[3:].strip().strip('"')
        # renames: "R  old -> new"
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip().strip('"')
        if _safe_change_path(root_path, rel) is None:
            continue
        untracked = status == "??"
        if untracked:
            dcode, diff, _derr = await _git(
                root_path, "diff", "--no-index", "--", "/dev/null", rel
            )
            # git diff --no-index exits 1 when files differ — that's success.
            if dcode not in (0, 1):
                diff = ""
        else:
            _dcode, diff, _derr = await _git(root_path, "diff", "HEAD", "--", rel)
        # Freshness for the review lanes: when the change last moved.
        try:
            mtime = int(os.path.getmtime(os.path.join(root_path, rel)))
        except OSError:
            mtime = None  # deleted files have no mtime — age unknown
        files.append(
            {
                "path": rel,
                "status": "untracked" if untracked else status.strip() or "modified",
                "diff": diff[:MAX_DIFF_BYTES],
                "truncated": len(diff) > MAX_DIFF_BYTES,
                "mtime": mtime,
            }
        )
    return {"git": True, "files": files}


async def git_apply(root_path: str, message: str, paths: List[str]) -> Dict[str, Any]:
    """Stage + commit the reviewed paths (scoped — never a blanket add)."""
    if not paths:
        raise WorkspaceError("no paths to apply")
    safe: List[str] = []
    for rel in paths:
        if _safe_change_path(root_path, rel) is not None:
            safe.append(rel)
    if not safe:
        raise WorkspaceError("no valid paths to apply")
    code, _out, err = await _git(root_path, "add", "--", *safe)
    if code != 0:
        raise WorkspaceError(f"git add failed: {err.strip()[:200]}")
    commit_message = (message or "").strip() or "sntnl: apply agent edits"
    code, _out, err = await _git(root_path, "commit", "-m", commit_message[:400], "--", *safe)
    if code != 0:
        raise WorkspaceError(f"git commit failed: {err.strip()[:200]}")
    code, out, _err = await _git(root_path, "rev-parse", "--short", "HEAD")
    return {"committed": True, "rev": out.strip() if code == 0 else "", "paths": safe}


async def git_revert(root_path: str, paths: List[str]) -> Dict[str, Any]:
    """Per-file restore of reviewed changes.

    Tracked files: `git checkout HEAD -- <path>`. Untracked files: unlinked
    only if git currently reports them as an untracked change — so a crafted
    path list can't delete an untracked file the operator never reviewed.
    Never `git clean` — the blast radius stays scoped to the reviewed paths.
    """
    if not paths:
        raise WorkspaceError("no paths to revert")
    # The current untracked-change set, to gate deletions against.
    changes = await git_changes(root_path)
    untracked_now = {
        f["path"] for f in changes.get("files", []) if f.get("status") == "untracked"
    }
    reverted: List[str] = []
    for rel in paths:
        resolved = _safe_change_path(root_path, rel)
        if resolved is None:
            continue
        code, out, _err = await _git(root_path, "ls-files", "--error-unmatch", "--", rel)
        if code == 0:
            code, _out, err = await _git(root_path, "checkout", "HEAD", "--", rel)
            if code != 0:
                raise WorkspaceError(f"git checkout failed for {rel}: {err.strip()[:200]}")
            reverted.append(rel)
        elif rel in untracked_now and os.path.isfile(resolved):
            os.unlink(resolved)
            reverted.append(rel)
    return {"reverted": reverted}
