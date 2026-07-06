"""Confinement + git-flow coverage for the S.N.T.N.L CODE workspace service."""

import os
import subprocess

import pytest

from services.workspace import (
    WorkspaceError,
    git_apply,
    git_changes,
    git_revert,
    list_dir,
    list_roots,
    read_file,
    resolve_in_root,
    write_file,
)


@pytest.fixture()
def root(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("# readme\n")
    return str(tmp_path)


@pytest.fixture()
def git_root(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)
    return root


# ── confinement ──

@pytest.mark.parametrize("escape", ["../outside.txt", "/etc/hostname", "src/../../up.txt"])
def test_resolve_rejects_escapes(root, escape):
    with pytest.raises(ValueError):
        resolve_in_root(root, escape)


def test_resolve_rejects_symlink_escape(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("nope")
    os.symlink(outside / "secret.txt", os.path.join(root, "link.txt"))
    with pytest.raises(ValueError):
        resolve_in_root(root, "link.txt")


def test_resolve_rejects_sensitive_names(root):
    os.makedirs(os.path.join(root, ".ssh"), exist_ok=True)
    with pytest.raises(ValueError):
        resolve_in_root(root, ".ssh/config")


# ── file surface ──

def test_list_read_write_roundtrip(root):
    entries = list_dir(root, "")
    names = {e["name"] for e in entries}
    assert {"src", "README.md"} <= names
    assert entries[0]["type"] == "dir"  # dirs sort first

    data = read_file(root, "src/app.py")
    assert data["content"] == "print('hi')\n"
    assert data["binary"] is False

    write_file(root, "src/app.py", "print('bye')\n")
    assert read_file(root, "src/app.py")["content"] == "print('bye')\n"


def test_read_binary_detected(root):
    with open(os.path.join(root, "blob.bin"), "wb") as fh:
        fh.write(b"\x00\x01\x02")
    assert read_file(root, "blob.bin")["binary"] is True


def test_write_size_cap(root):
    with pytest.raises(WorkspaceError):
        write_file(root, "big.txt", "x" * (1024 * 1024 + 1))


def test_write_missing_parent_rejected(root):
    with pytest.raises(WorkspaceError):
        write_file(root, "nope/deep/file.txt", "x")


# ── git flow ──

@pytest.mark.asyncio
async def test_git_changes_apply_revert_cycle(git_root):
    # no changes yet
    clean = await git_changes(git_root)
    assert clean == {"git": True, "files": []}

    # modify tracked + add untracked
    write_file(git_root, "README.md", "# changed\n")
    write_file(git_root, "src/new.py", "x = 1\n")

    changes = await git_changes(git_root)
    by_path = {f["path"]: f for f in changes["files"]}
    assert set(by_path) == {"README.md", "src/new.py"}
    assert by_path["src/new.py"]["status"] == "untracked"
    assert "# changed" in by_path["README.md"]["diff"]

    # revert the tracked change; untracked survives
    await git_revert(git_root, ["README.md"])
    assert read_file(git_root, "README.md")["content"] == "# readme\n"

    # apply the untracked file
    result = await git_apply(git_root, "add new module", ["src/new.py"])
    assert result["committed"] is True
    assert (await git_changes(git_root))["files"] == []

    # revert an untracked file deletes exactly that file
    write_file(git_root, "scratch.txt", "tmp\n")
    await git_revert(git_root, ["scratch.txt"])
    assert not os.path.exists(os.path.join(git_root, "scratch.txt"))


@pytest.mark.asyncio
async def test_git_changes_non_git_root(root):
    assert await git_changes(root) == {"git": False, "files": []}


@pytest.mark.asyncio
async def test_git_apply_rejects_empty_and_escapes(git_root):
    with pytest.raises(WorkspaceError):
        await git_apply(git_root, "msg", [])
    with pytest.raises(WorkspaceError):
        await git_apply(git_root, "msg", ["../outside.txt"])


# ── roots from settings ──

def test_list_roots_vets_entries(monkeypatch, root):
    monkeypatch.setattr(
        "src.settings.load_settings",
        lambda: {
            "sntnl_workspace_roots": [
                {"id": "good", "label": "Repo", "path": root},
                {"id": "gone", "path": os.path.join(root, "missing")},
                {"id": "slash", "path": "/"},
                "not-a-dict",
            ]
        },
    )
    roots = list_roots()
    assert set(roots) == {"good"}
    assert roots["good"]["label"] == "Repo"
    assert roots["good"]["path"] == os.path.realpath(root)


@pytest.mark.asyncio
async def test_git_apply_rejects_pathspec_magic(git_root):
    with pytest.raises(WorkspaceError):
        await git_apply(git_root, "msg", [":/*"])
    with pytest.raises(WorkspaceError):
        await git_apply(git_root, "msg", [":(top)README.md"])
    with pytest.raises(WorkspaceError):
        await git_apply(git_root, "msg", ["--force"])


@pytest.mark.asyncio
async def test_git_apply_rejects_dot_and_glob(git_root):
    # '.' resolves to the root; '*' / globs would expand across the tree.
    write_file(git_root, "README.md", "# edited\n")
    write_file(git_root, "extra.py", "y = 2\n")
    for bad in (".", "*", "src/*", "READ??.md", "[a-z].py"):
        with pytest.raises(WorkspaceError):
            await git_apply(git_root, "msg", [bad])
    # the real per-file path still works
    result = await git_apply(git_root, "scoped", ["README.md"])
    assert result["committed"] is True
    # extra.py was NOT swept into the commit
    assert "extra.py" in {f["path"] for f in (await git_changes(git_root))["files"]}


@pytest.mark.asyncio
async def test_git_revert_dot_rejected_and_untracked_gated(git_root):
    write_file(git_root, "README.md", "# edited\n")
    write_file(git_root, "unreviewed.txt", "keep me\n")
    # '.' would checkout the whole tree — rejected, nothing reverted
    assert await git_revert(git_root, ["."]) == {"reverted": []}
    assert read_file(git_root, "README.md")["content"] == "# edited\n"
    # an untracked file present in the change set can be reverted (deleted)
    await git_revert(git_root, ["unreviewed.txt"])
    assert not os.path.exists(os.path.join(git_root, "unreviewed.txt"))
