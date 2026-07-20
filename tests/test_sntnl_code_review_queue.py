"""CONDUCTOR review queue (P2): working-tree CHANGES folded into the chapters.

Pins the seams that make the fold-in honest: the RUNS view must fetch the
real working-tree diff alongside run history, queue applies must stay scoped
to a single reviewed path (never a blanket apply), commit attribution must
name the run the row belongs to, and the worktree per-file REJECT ban from
the flat diff cards carries over to queue rows.
"""
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_CODE_JS = _REPO / "static" / "sntnl" / "js" / "code.js"


def _src() -> str:
    return _CODE_JS.read_text(encoding="utf-8")


def test_conductor_fetches_working_tree_diff_with_runs():
    src = _src()
    load = src[src.index("async function loadRuns()") : src.index("async function toggleRuns()")]
    assert "encodeURIComponent(rootId)}/diff`" in load
    assert "mergeReviewQueue(" in load


def test_queue_apply_is_single_path_and_attributes_the_run():
    src = _src()
    assert "JSON.stringify({ paths: [path], message: '' })" in src
    assert "recordCommitRev(result.rev, runId || state.lastRun?.runId)" in src
    # Run file rows name their run explicitly for attribution.
    assert "queueRowActions(f.path, run.id)" in src


def test_queue_reject_is_single_path_revert():
    src = _src()
    reject = src[src.index("async function queueReject(") : src.index("function openQueueReview(")]
    assert "api('/revert')" in reject
    assert "JSON.stringify({ paths: [path] })" in reject


def test_worktree_reject_ban_carries_to_queue_rows():
    src = _src()
    # Same pin as the flat diff cards (test_sntnl_code_agent_contract):
    # worktree sources never grow a per-file REJECT.
    assert src.count("if (state.diffSource !== 'worktree') actions.appendChild(reject)") == 2


def test_settled_queue_entries_stay_on_the_board():
    src = _src()
    merge = src[src.index("function mergeReviewQueue(") : src.index("function queueEntry(")]
    assert "entry.status === 'applied' || entry.status === 'rejected'" in merge


def test_opening_a_queue_file_marks_it_viewed():
    src = _src()
    opened = src[src.index("function openQueueReview(") : src.index("function conductorQueueBar(")]
    assert "entry.status = 'viewed'" in opened
    assert "refreshQueueUi()" in opened
