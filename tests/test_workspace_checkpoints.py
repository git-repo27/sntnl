"""Git-ref checkpoint coverage for the S.N.T.N.L CODE workspace."""

import hashlib
import os
import subprocess

import pytest

from services.workspace import MAX_DIFF_BYTES, WorkspaceError
from services.workspace.checkpoints import (
    capture,
    delete_refs,
    diff_refs,
    list_refs,
    restore,
)


def _git(root, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _init_repo(path, *, commit=True):
    path.mkdir(exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "checkpoint@test")
    _git(path, "config", "user.name", "Checkpoint Test")
    (path / ".gitignore").write_text("ignored.log\n")
    (path / "tracked.txt").write_text("initial\n")
    if commit:
        _git(path, "add", "-A")
        _git(path, "commit", "-qm", "initial")
    return path


@pytest.fixture()
def checkpoint_repo(tmp_path):
    return _init_repo(tmp_path / "repo")


@pytest.mark.asyncio
async def test_capture_preserves_status_and_real_index_and_includes_untracked(checkpoint_repo):
    root = checkpoint_repo
    (root / "tracked.txt").write_text("working edit\n")
    (root / "staged.txt").write_text("staged\n")
    _git(root, "add", "staged.txt")
    (root / "untracked.txt").write_text("untracked\n")
    (root / "ignored.log").write_text("ignored\n")

    status_before = _git(root, "status", "--porcelain").stdout
    index_path = root / ".git" / "index"
    index_hash_before = hashlib.sha256(index_path.read_bytes()).hexdigest()
    index_mtime_before = index_path.stat().st_mtime_ns

    result = await capture(str(root), "run_1", 0)

    assert hashlib.sha256(index_path.read_bytes()).hexdigest() == index_hash_before
    assert index_path.stat().st_mtime_ns == index_mtime_before
    assert _git(root, "status", "--porcelain").stdout == status_before
    assert _git(root, "show", f"{result['ref']}:tracked.txt").stdout == b"working edit\n"
    assert _git(root, "show", f"{result['ref']}:staged.txt").stdout == b"staged\n"
    assert _git(root, "show", f"{result['ref']}:untracked.txt").stdout == b"untracked\n"
    assert _git(root, "cat-file", "-e", f"{result['ref']}:ignored.log", check=False).returncode != 0


@pytest.mark.asyncio
async def test_capture_works_with_unborn_head(tmp_path):
    root = _init_repo(tmp_path / "unborn", commit=False)
    (root / "new.txt").write_text("new repository\n")

    result = await capture(str(root), "unborn", 0)

    assert _git(root, "show", f"{result['ref']}:new.txt").stdout == b"new repository\n"
    parents = _git(root, "rev-list", "--parents", "-n", "1", result["commit"]).stdout.split()
    assert parents == [result["commit"].encode()]


@pytest.mark.asyncio
async def test_diff_refs_attributes_two_sequential_runs(checkpoint_repo):
    root = checkpoint_repo
    run_one_before = await capture(str(root), "run1", 0)
    (root / "tracked.txt").write_text("run one\n")
    (root / "run-one.txt").write_text("created by run one\n")
    run_one_after = await capture(str(root), "run1", 1)

    run_two_before = await capture(str(root), "run2", 0)
    (root / "tracked.txt").write_text("run two\n")
    (root / "run-two.txt").write_text("created by run two\n")
    run_two_after = await capture(str(root), "run2", 1)

    first = await diff_refs(str(root), run_one_before["ref"], run_one_after["ref"])
    second = await diff_refs(str(root), run_two_before["ref"], run_two_after["ref"])
    first_by_path = {item["path"]: item for item in first["files"]}
    second_by_path = {item["path"]: item for item in second["files"]}

    assert set(first_by_path) == {"tracked.txt", "run-one.txt"}
    assert first_by_path["run-one.txt"]["status"] == "A"
    assert "created by run one" in first_by_path["run-one.txt"]["diff"]
    assert set(second_by_path) == {"tracked.txt", "run-two.txt"}
    assert "run one" in second_by_path["tracked.txt"]["diff"]
    assert "run two" in second_by_path["tracked.txt"]["diff"]


@pytest.mark.asyncio
async def test_diff_refs_truncates_oversized_diff(checkpoint_repo):
    root = checkpoint_repo
    before = await capture(str(root), "large", 0)
    (root / "large.txt").write_text("changed line\n" * (MAX_DIFF_BYTES // 8))
    after = await capture(str(root), "large", 1)

    result = await diff_refs(str(root), before["ref"], after["ref"])
    item = next(row for row in result["files"] if row["path"] == "large.txt")

    assert item["truncated"] is True
    assert len(item["diff"].encode("utf-8")) <= MAX_DIFF_BYTES


@pytest.mark.asyncio
async def test_diff_refs_rejects_invalid_or_missing_refs(checkpoint_repo):
    root = str(checkpoint_repo)
    valid = (await capture(root, "valid", 0))["ref"]
    with pytest.raises(WorkspaceError, match="invalid checkpoint ref"):
        await diff_refs(root, "HEAD", valid)
    with pytest.raises(WorkspaceError, match="checkpoint ref not found"):
        await diff_refs(root, valid, "refs/sntnl/ckpt/missing/1")


@pytest.mark.asyncio
async def test_restore_returns_worktree_and_index_to_snapshot(checkpoint_repo):
    root = checkpoint_repo
    before = await capture(str(root), "restore", 0)
    (root / "tracked.txt").write_text("edited\n")
    (root / "new.txt").write_text("remove me\n")
    _git(root, "add", "tracked.txt")

    result = await restore(str(root), before["ref"])

    assert result == {"restored": True, "ref": before["ref"]}
    assert (root / "tracked.txt").read_text() == "initial\n"
    assert not (root / "new.txt").exists()
    assert _git(root, "status", "--porcelain").stdout == b""
    assert _git(root, "diff", "--quiet").returncode == 0


@pytest.mark.asyncio
async def test_restore_never_deletes_path_that_escapes_root(checkpoint_repo, tmp_path):
    root = checkpoint_repo
    before = await capture(str(root), "confined", 0)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n")
    os.symlink(outside, root / "escape.txt")

    await restore(str(root), before["ref"])

    assert outside.read_text() == "keep\n"
    assert (root / "escape.txt").is_symlink()


@pytest.mark.asyncio
async def test_list_and_delete_refs(checkpoint_repo):
    root = str(checkpoint_repo)
    one = await capture(root, "listed", 0)
    two = await capture(root, "listed", 1)
    await capture(root, "other", 0)

    rows = await list_refs(root, "listed")
    assert [row["ref"] for row in rows] == [one["ref"], two["ref"]]
    assert [row["seq"] for row in rows] == [0, 1]

    result = await delete_refs(root, [one["ref"], "refs/sntnl/ckpt/missing/0"])
    assert result["deleted"] == [one["ref"], "refs/sntnl/ckpt/missing/0"]
    assert [row["ref"] for row in await list_refs(root, "listed")] == [two["ref"]]


@pytest.mark.asyncio
async def test_checkpoint_functions_handle_non_git_roots(tmp_path):
    root = str(tmp_path)
    with pytest.raises(WorkspaceError, match="not a git repository"):
        await capture(root, "run", 0)
    with pytest.raises(WorkspaceError, match="not a git repository"):
        await diff_refs(root, "refs/sntnl/ckpt/run/0", "refs/sntnl/ckpt/run/1")
    with pytest.raises(WorkspaceError, match="not a git repository"):
        await restore(root, "refs/sntnl/ckpt/run/0")
    assert await list_refs(root) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("run_id", "seq"),
    [("", 0), ("bad/run", 0), ("x" * 65, 0), ("run", -1), ("run", 1000), ("run", True)],
)
async def test_capture_validates_run_id_and_seq_before_git(tmp_path, run_id, seq):
    with pytest.raises(WorkspaceError, match="invalid checkpoint"):
        await capture(str(tmp_path), run_id, seq)
