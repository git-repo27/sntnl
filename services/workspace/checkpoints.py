"""Git-ref snapshots for individual CODE workspace agent runs."""

from __future__ import annotations

import os
import re
import tempfile
from typing import Any, Dict, List, Optional

from services.workspace import (
    MAX_DIFF_BYTES,
    WorkspaceError,
    _git,
    _safe_change_path,
    is_git_root,
)


_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REF_RE = re.compile(
    r"^refs/sntnl/ckpt/(?P<run_id>[A-Za-z0-9_-]{1,64})/(?P<seq>[0-9]{1,3})$"
)


def _validate_run_id(run_id: object) -> str:
    if not isinstance(run_id, str) or _RUN_ID_RE.fullmatch(run_id) is None:
        raise WorkspaceError("invalid checkpoint run_id")
    return run_id


def _validate_seq(seq: object) -> int:
    if type(seq) is not int or not 0 <= seq <= 999:
        raise WorkspaceError("invalid checkpoint seq")
    return seq


def _validate_ref(ref: object) -> str:
    if not isinstance(ref, str) or _REF_RE.fullmatch(ref) is None:
        raise WorkspaceError("invalid checkpoint ref")
    return ref


async def _require_git(root_path: str) -> None:
    if not await is_git_root(root_path):
        raise WorkspaceError("not a git repository")


async def _verify_ref(root_path: str, ref: str) -> str:
    code, out, _err = await _git(root_path, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if code != 0:
        raise WorkspaceError("checkpoint ref not found")
    return out.strip()


async def capture(root_path: str, run_id: str, seq: int) -> Dict[str, str]:
    """Capture tracked and non-ignored untracked files without using the real index."""
    safe_run_id = _validate_run_id(run_id)
    safe_seq = _validate_seq(seq)
    await _require_git(root_path)

    ref = f"refs/sntnl/ckpt/{safe_run_id}/{safe_seq}"
    with tempfile.TemporaryDirectory(prefix="sntnl-ckpt-") as temp_dir:
        temp_index = os.path.join(temp_dir, "index")
        index_env = {"GIT_INDEX_FILE": temp_index}

        code, _out, err = await _git(root_path, "add", "-A", env=index_env)
        if code != 0:
            raise WorkspaceError(f"checkpoint git add failed: {err.strip()[:200]}")

        code, tree, err = await _git(root_path, "write-tree", env=index_env)
        if code != 0:
            raise WorkspaceError(f"checkpoint write-tree failed: {err.strip()[:200]}")

        parent_code, parent, _parent_err = await _git(root_path, "rev-parse", "--verify", "HEAD")
        commit_args = ["commit-tree", tree.strip()]
        if parent_code == 0:
            commit_args.extend(["-p", parent.strip()])
        commit_args.extend(["-m", f"sntnl checkpoint {safe_run_id}/{safe_seq}"])
        code, commit, err = await _git(root_path, *commit_args, env=index_env)
        if code != 0:
            raise WorkspaceError(f"checkpoint commit-tree failed: {err.strip()[:200]}")

    commit_sha = commit.strip()
    code, _out, err = await _git(root_path, "update-ref", ref, commit_sha)
    if code != 0:
        raise WorkspaceError(f"checkpoint update-ref failed: {err.strip()[:200]}")
    return {"ref": ref, "commit": commit_sha}


async def diff_refs(root_path: str, ref_from: str, ref_to: str) -> Dict[str, Any]:
    """Return per-file diffs between two validated checkpoint refs."""
    safe_from = _validate_ref(ref_from)
    safe_to = _validate_ref(ref_to)
    await _require_git(root_path)
    await _verify_ref(root_path, safe_from)
    await _verify_ref(root_path, safe_to)

    code, out, err = await _git(
        root_path,
        "diff",
        "--no-renames",
        "--name-status",
        "-z",
        safe_from,
        safe_to,
    )
    if code != 0:
        raise WorkspaceError(f"checkpoint diff failed: {err.strip()[:200]}")

    fields = out.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    files: List[Dict[str, Any]] = []
    for offset in range(0, len(fields) - 1, 2):
        status, rel = fields[offset], fields[offset + 1]
        if _safe_change_path(root_path, rel) is None:
            continue
        code, diff, diff_err = await _git(
            root_path, "diff", safe_from, safe_to, "--", rel
        )
        if code != 0:
            raise WorkspaceError(
                f"checkpoint diff failed for {rel}: {diff_err.strip()[:200]}"
            )
        raw = diff.encode("utf-8")
        files.append(
            {
                "path": rel,
                "status": status,
                "diff": raw[:MAX_DIFF_BYTES].decode("utf-8", errors="replace"),
                "truncated": len(raw) > MAX_DIFF_BYTES,
            }
        )
    return {"git": True, "files": files}


async def restore(root_path: str, ref: str) -> Dict[str, Any]:
    """Restore safe working-tree paths and the index to a checkpoint tree."""
    safe_ref = _validate_ref(ref)
    await _require_git(root_path)
    await _verify_ref(root_path, safe_ref)

    code, ref_out, err = await _git(root_path, "ls-tree", "-r", "-z", "--name-only", safe_ref)
    if code != 0:
        raise WorkspaceError(f"checkpoint ls-tree failed: {err.strip()[:200]}")
    ref_paths = {path for path in ref_out.split("\0") if path}

    code, current_out, err = await _git(
        root_path, "ls-files", "-c", "-o", "-z", "--exclude-standard"
    )
    if code != 0:
        raise WorkspaceError(f"checkpoint ls-files failed: {err.strip()[:200]}")
    current_paths = {path for path in current_out.split("\0") if path}

    root_real = os.path.realpath(root_path)
    for rel in sorted(current_paths - ref_paths):
        if _safe_change_path(root_path, rel) is None:
            continue
        lexical_path = os.path.join(root_real, rel)
        if os.path.lexists(lexical_path) and not os.path.isdir(lexical_path):
            try:
                os.unlink(lexical_path)
            except OSError as exc:
                raise WorkspaceError(f"cannot remove {rel}: {exc}") from exc

    safe_ref_paths = [
        rel for rel in sorted(ref_paths) if _safe_change_path(root_path, rel) is not None
    ]
    for offset in range(0, len(safe_ref_paths), 100):
        chunk = safe_ref_paths[offset : offset + 100]
        code, _out, err = await _git(
            root_path, "restore", f"--source={safe_ref}", "--worktree", "--", *chunk
        )
        if code != 0:
            raise WorkspaceError(f"checkpoint restore failed: {err.strip()[:200]}")

    code, _out, err = await _git(root_path, "read-tree", safe_ref)
    if code != 0:
        raise WorkspaceError(f"checkpoint index reset failed: {err.strip()[:200]}")
    return {"restored": True, "ref": safe_ref}


async def list_refs(root_path: str, run_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """List checkpoint refs, optionally restricted to one validated run id."""
    safe_run_id = _validate_run_id(run_id) if run_id is not None else None
    if not await is_git_root(root_path):
        return []
    code, out, err = await _git(
        root_path,
        "for-each-ref",
        "--format=%(refname)\t%(objectname)",
        "refs/sntnl/ckpt/",
    )
    if code != 0:
        raise WorkspaceError(f"checkpoint ref listing failed: {err.strip()[:200]}")

    rows: List[Dict[str, Any]] = []
    for line in out.splitlines():
        try:
            ref_name, commit = line.split("\t", 1)
        except ValueError:
            continue
        match = _REF_RE.fullmatch(ref_name)
        if match is None or (safe_run_id is not None and match.group("run_id") != safe_run_id):
            continue
        rows.append(
            {
                "ref": ref_name,
                "run_id": match.group("run_id"),
                "seq": int(match.group("seq")),
                "commit": commit,
            }
        )
    rows.sort(key=lambda row: (row["run_id"], row["seq"]))
    return rows


async def delete_refs(root_path: str, refs: List[str]) -> Dict[str, Any]:
    """Best-effort deletion of validated checkpoint refs."""
    if not isinstance(refs, list):
        raise WorkspaceError("checkpoint refs list required")
    safe_refs = [_validate_ref(ref) for ref in refs]
    await _require_git(root_path)
    deleted: List[str] = []
    for ref in safe_refs:
        code, _out, _err = await _git(root_path, "update-ref", "-d", ref)
        if code == 0:
            deleted.append(ref)
    return {"deleted": deleted}
