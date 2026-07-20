"""Isolated git-worktree coverage for the S.N.T.N.L CODE workspace."""

import os
import subprocess

import pytest

from services.workspace import WorkspaceError
from services.workspace import worktrees
from services.workspace.worktrees import (
    changes,
    create,
    list_for_root,
    remove,
    transfer,
    worktree_dir,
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
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "worktree@test")
    _git(path, "config", "user.name", "Worktree Test")
    (path / "tracked.txt").write_text("line one\ninitial\nline three\n")
    (path / "delete-me.txt").write_text("delete me\n")
    if commit:
        _git(path, "add", "-A")
        _git(path, "commit", "-qm", "initial")
    return path


@pytest.fixture(autouse=True)
def isolated_data_dir(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(worktrees, "DATA_DIR", str(data_dir))
    return data_dir


@pytest.fixture()
def repo(tmp_path):
    return _init_repo(tmp_path / "repo")


@pytest.mark.asyncio
async def test_create_uses_head_and_rejects_duplicate(repo):
    head = _git(repo, "rev-parse", "HEAD").stdout.decode().strip()

    result = await create(str(repo), "root-1", "run_1")

    assert result == {"path": worktree_dir("root-1", "run_1"), "base": head}
    assert os.path.isdir(result["path"])
    assert _git(result["path"], "rev-parse", "HEAD").stdout.decode().strip() == head
    assert await list_for_root(str(repo), "root-1") == [
        {"run_id": "run_1", "path": result["path"]}
    ]
    with pytest.raises(WorkspaceError, match="already exists"):
        await create(str(repo), "root-1", "run_1")


@pytest.mark.asyncio
async def test_create_rejects_non_git_root(tmp_path):
    with pytest.raises(WorkspaceError, match="not a git repository"):
        await create(str(tmp_path / "plain"), "root", "run")


@pytest.mark.asyncio
async def test_create_rejects_unborn_head_cleanly(tmp_path):
    root = _init_repo(tmp_path / "unborn", commit=False)

    with pytest.raises(WorkspaceError, match="workspace has no commits yet"):
        await create(str(root), "root", "run")


@pytest.mark.asyncio
async def test_changes_reports_worktree_only_and_leaves_real_root_untouched(repo):
    status_before = _git(repo, "status", "--porcelain=v1", "-z").stdout
    created = await create(str(repo), "root", "changes")
    worktree = created["path"]
    with open(os.path.join(worktree, "tracked.txt"), "w") as fh:
        fh.write("line one\nagent edit\nline three\n")
    with open(os.path.join(worktree, "new.txt"), "w") as fh:
        fh.write("agent created\n")

    result = await changes(str(repo), "root", "changes")
    by_path = {row["path"]: row for row in result["files"]}

    assert result["git"] is True
    assert set(by_path) == {"tracked.txt", "new.txt"}
    assert "agent edit" in by_path["tracked.txt"]["diff"]
    assert by_path["new.txt"]["status"] == "untracked"
    assert "agent created" in by_path["new.txt"]["diff"]
    assert (repo / "tracked.txt").read_text() == "line one\ninitial\nline three\n"
    assert not (repo / "new.txt").exists()
    assert _git(repo, "status", "--porcelain=v1", "-z").stdout == status_before


@pytest.mark.asyncio
async def test_changes_rejects_an_unregistered_directory(repo):
    path = worktree_dir("root", "unregistered")
    os.makedirs(path)

    with pytest.raises(WorkspaceError, match="not registered"):
        await changes(str(repo), "root", "unregistered")


@pytest.mark.asyncio
async def test_transfer_modified_file_commits_only_requested_path(repo):
    old_head = _git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    created = await create(str(repo), "root", "edited")
    worktree = created["path"]
    with open(os.path.join(worktree, "tracked.txt"), "w") as fh:
        fh.write("line one\ntransferred edit\nline three\n")
    with open(os.path.join(worktree, "not-requested.txt"), "w") as fh:
        fh.write("stay isolated\n")

    result = await transfer(
        str(repo), "root", "edited", ["tracked.txt"], "apply tracked edit"
    )

    assert result["committed"] is True
    assert result["paths"] == ["tracked.txt"]
    assert (repo / "tracked.txt").read_text() == (
        "line one\ntransferred edit\nline three\n"
    )
    assert not (repo / "not-requested.txt").exists()
    assert os.path.isdir(worktree)
    assert _git(repo, "rev-parse", "HEAD^").stdout.decode().strip() == old_head
    assert _git(repo, "show", "--pretty=", "--name-only", "HEAD").stdout == b"tracked.txt\n"
    assert _git(repo, "status", "--porcelain").stdout == b""


@pytest.mark.asyncio
async def test_transfer_new_file_creates_and_commits_it(repo):
    created = await create(str(repo), "root", "new-file")
    new_path = os.path.join(created["path"], "created.txt")
    with open(new_path, "w") as fh:
        fh.write("new from agent\n")

    result = await transfer(
        str(repo), "root", "new-file", ["created.txt"], "add created file"
    )

    assert result["paths"] == ["created.txt"]
    assert (repo / "created.txt").read_text() == "new from agent\n"
    assert _git(repo, "show", "HEAD:created.txt").stdout == b"new from agent\n"


@pytest.mark.asyncio
async def test_transfer_deleted_file_stages_and_commits_deletion(repo):
    created = await create(str(repo), "root", "deleted")
    os.unlink(os.path.join(created["path"], "delete-me.txt"))

    result = await transfer(
        str(repo), "root", "deleted", ["delete-me.txt"], "remove deleted file"
    )

    assert result["paths"] == ["delete-me.txt"]
    assert not (repo / "delete-me.txt").exists()
    assert _git(repo, "show", "--pretty=", "--name-status", "HEAD").stdout == (
        b"D\tdelete-me.txt\n"
    )
    assert _git(repo, "status", "--porcelain").stdout == b""


@pytest.mark.asyncio
async def test_transfer_conflict_names_path_and_leaves_failed_file_unchanged(repo):
    created = await create(str(repo), "root", "conflict")
    worktree_file = os.path.join(created["path"], "tracked.txt")
    with open(worktree_file, "w") as fh:
        fh.write("line one\nagent version\nline three\n")
    (repo / "tracked.txt").write_text("line one\noperator version\nline three\n")
    root_before = (repo / "tracked.txt").read_bytes()
    head_before = _git(repo, "rev-parse", "HEAD").stdout

    with pytest.raises(
        WorkspaceError,
        match=r"applied: none; failed: tracked\.txt",
    ):
        await transfer(str(repo), "root", "conflict", ["tracked.txt"], "conflict")

    assert (repo / "tracked.txt").read_bytes() == root_before
    assert _git(repo, "rev-parse", "HEAD").stdout == head_before
    assert _git(repo, "status", "--porcelain").stdout == b" M tracked.txt\n"


@pytest.mark.asyncio
async def test_transfer_rejects_traversal_before_applying_any_path(repo, tmp_path):
    created = await create(str(repo), "root", "traversal")
    with open(os.path.join(created["path"], "tracked.txt"), "w") as fh:
        fh.write("line one\nshould not transfer\nline three\n")
    head_before = _git(repo, "rev-parse", "HEAD").stdout

    with pytest.raises(WorkspaceError, match="invalid transfer path"):
        await transfer(
            str(repo),
            "root",
            "traversal",
            ["tracked.txt", "../outside.txt"],
            "reject traversal",
        )

    assert (repo / "tracked.txt").read_text() == "line one\ninitial\nline three\n"
    assert not (tmp_path / "outside.txt").exists()
    assert _git(repo, "rev-parse", "HEAD").stdout == head_before
    assert _git(repo, "status", "--porcelain").stdout == b""


@pytest.mark.asyncio
async def test_remove_deletes_and_prunes_worktree(repo):
    created = await create(str(repo), "root", "remove-me")
    path = created["path"]
    assert path.encode() in _git(repo, "worktree", "list", "--porcelain").stdout

    assert await remove(str(repo), "root", "remove-me") == {"removed": True}
    assert not os.path.exists(path)
    assert path.encode() not in _git(repo, "worktree", "list", "--porcelain").stdout
    assert await remove(str(repo), "root", "remove-me") == {"removed": False}


@pytest.mark.asyncio
async def test_remove_is_confined_even_with_crafted_ids_and_symlinks(
    repo, isolated_data_dir, tmp_path
):
    with pytest.raises(WorkspaceError, match="invalid worktree run_id"):
        worktree_dir("root", "../escape")
    with pytest.raises(WorkspaceError, match="invalid workspace root_id"):
        await remove(str(repo), "../root", "run")

    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("keep\n")
    managed_root = isolated_data_dir / "worktrees" / "root"
    managed_root.mkdir(parents=True)
    os.symlink(outside, managed_root / "linked-run")

    with pytest.raises(WorkspaceError, match="outside the managed directory"):
        await remove(str(repo), "root", "linked-run")
    assert marker.read_text() == "keep\n"
