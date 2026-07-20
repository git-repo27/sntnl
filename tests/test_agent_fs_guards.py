"""Agent filesystem guards (2026-07-20 test-flight trends).

Observed failure mode: a wrong path guess reads as "not found", and the
model's next move is a blind write_file that clobbers real content. Two
guards: read misses suggest same-name matches under the confinement root,
and write_file refuses to replace an existing non-empty file without an
explicit overwrite=true.
"""
import asyncio
import importlib
import json
import sys

import pytest


def _live(name):
    # Other suite modules re-import these under fresh module objects; a
    # collection-time binding can go stale. Always act on the live one.
    return sys.modules.get(name) or importlib.import_module(name)


def _tools():
    fs = _live("src.agent_tools.filesystem_tools")
    return fs.ReadFileTool(), fs.WriteFileTool()


@pytest.fixture()
def workspace(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "refresh.py").write_text("x = 1\n")
    te = _live("src.tool_execution")
    token = te._active_workspace.set(str(tmp_path))
    try:
        yield tmp_path
    finally:
        te._active_workspace.reset(token)


def test_read_miss_suggests_same_name_matches(workspace):
    read, _ = _tools()
    result = asyncio.run(read.execute(json.dumps({"path": "refresh.py"}), {}))
    assert result["exit_code"] == 1
    assert "same filename exists at: sub/refresh.py" in result["error"]


def test_read_miss_without_match_points_at_glob(workspace):
    read, _ = _tools()
    result = asyncio.run(read.execute(json.dumps({"path": "nope.py"}), {}))
    assert result["exit_code"] == 1
    assert "use glob or ls" in result["error"]


def test_write_refuses_blind_overwrite(workspace):
    _, write = _tools()
    result = asyncio.run(
        write.execute(json.dumps({"path": "sub/refresh.py", "content": "clobber"}), {})
    )
    assert result["exit_code"] == 1
    assert "already exists" in result["error"]
    assert (workspace / "sub" / "refresh.py").read_text() == "x = 1\n"


def test_write_overwrite_flag_and_new_files_pass(workspace):
    _, write = _tools()
    ok = asyncio.run(write.execute(
        json.dumps({"path": "sub/refresh.py", "content": "new", "overwrite": True}), {}
    ))
    assert ok["exit_code"] == 0
    assert (workspace / "sub" / "refresh.py").read_text() == "new"
    fresh = asyncio.run(write.execute(
        json.dumps({"path": "brand_new.md", "content": "hi"}), {}
    ))
    assert fresh["exit_code"] == 0
    # Overwriting an EMPTY existing file needs no ceremony.
    (workspace / "empty.txt").write_text("")
    empty = asyncio.run(write.execute(
        json.dumps({"path": "empty.txt", "content": "filled"}), {}
    ))
    assert empty["exit_code"] == 0
