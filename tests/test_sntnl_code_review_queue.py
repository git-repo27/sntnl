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


def test_this_run_rail_uses_checkpoint_pair_and_shares_the_queue():
    src = _src()
    view = src[src.index("async function renderThisRunView(") : src.index("function thisRunHeader(")]
    # The rail renders the run's OWN diff (checkpoint pair), refreshes the
    # shared review queue, and scopes the center ‹ › walk to this run's files.
    assert "checkpoint-diff?${query}" in view
    assert "mergeReviewQueue(" in view
    assert "q.order = files.map((f) => f.path).filter((p) => q.byPath[p])" in view
    # Toggling THIS RUN renders the rail, not the flat card list.
    assert "if (state.thisRun) await renderThisRunView();" in src


def test_this_run_replay_and_agent_monitor_seams():
    src = _src()
    # Ordered call trail persisted for the replay (grouped lists lose order).
    assert "merge.calls = calls.slice(0, 60).map((c) => ({" in src
    # Hover swaps timestamp for template-derived phase — never an LLM.
    assert "function derivePhases(calls)" in src
    assert "code-sb-phase" in src
    # Monitor cards: collapsed settled view = completion time + run time only.
    assert "`${run.finished_at ? runTime(run.finished_at) : '—'} · ran ${fmtDuration(finished - started)}`" in src
    # Effort tag rides the model tag when known.
    assert "const effort = meta?.effort ? ` · ${meta.effort}` : ''" in src
    # Finish route stamps the run's OWN token spend: session totals minus the
    # baseline snapshotted at launch (chat runs reuse their chat's session,
    # so raw session totals are cumulative — 2026-07-21 sidebar audit).
    routes = (_REPO / "routes" / "sntnl_hud_routes.py").read_text(encoding="utf-8")
    assert '"tokens_baseline"' in routes
    assert 'int(sess.total_input_tokens or 0) - int(base.get("in") or 0)' in routes


def test_changes_lanes_seams():
    src = _src()
    # Provenance lanes claim files from recent runs; leftovers = manual lane.
    assert "function renderChangesLanes(files, runs)" in src
    assert "laneCard(null, manualRest, runs)" in src
    # Staged set commits before apply-all.
    # 2026-07-21 polish: selection survives a failed commit — staged paths
    # are cleared by settleQueuePaths only after the apply succeeds.
    assert "state.staged.size" in src and "applyPaths([...state.staged])" in src
    assert "function settleQueuePaths" in src
    # One-click review agent = PLAN-mode run, read-only by instruction.
    assert "setRunMode('plan')" in src and "Do not modify anything." in src
    # Freshness rides real mtimes from the server.
    services = (_REPO / "services" / "workspace" / "__init__.py").read_text(encoding="utf-8")
    assert chr(34) + "mtime" + chr(34) + ": mtime," in services
    # Desk verdict keys only when the center walk is open and not typing.
    assert "if (!reviewOpen || typing" in src
    # Review dispatch stamps review_of; verdict chips find it; vitals breathe.
    # (Captured synchronously at runAgent entry — pendingReviewOf is nulled by
    # dispatchLaneReview before the async body reads it; 2026-07-21 smoke fix.)
    assert "const runReviewOf = pendingReviewOf;" in src
    assert "review_of: runReviewOf," in src
    assert "r.meta?.review_of === laneKey" in src
    assert "code-ln-vitals" in src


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
    # 2026-07-21 sol-review fix: the verdict pins its root at click time so
    # a mid-flight root switch can't revert the wrong tree.
    assert "rootApi(verdictRoot, '/revert')" in reject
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
    opened = src[src.index("function openQueueReview(") : src.index("function queueNavRefs(")]
    assert "entry.status = 'viewed'" in opened
    assert "refreshQueueUi()" in opened


def test_center_nav_walks_sidebar_order_and_respects_worktree_ban():
    src = _src()
    html = (_REPO / "static" / "sntnl" / "sntnl.html").read_text(encoding="utf-8")
    for element in ("code-review-nav", "code-review-prev", "code-review-next",
                    "code-review-pos", "code-review-apply", "code-review-reject"):
        assert f'id="{element}"' in html
    nav = src[src.index("function queueNavUpdate(") : src.index("function queueNavStep(")]
    # Position + bounds come from the queue's sidebar order.
    assert "order.indexOf(path)" in nav
    assert "idx === 0" in nav and "idx === order.length - 1" in nav
    # Worktree sources never grow a REJECT (same pin as the diff cards).
    assert "nav.reject.hidden = state.diffSource === 'worktree'" in nav


def test_center_verdicts_advance_to_the_next_unsettled_file():
    src = _src()
    advance = src[src.index("function queueNavAdvance(") : src.index("async function queueNavApply(")]
    assert "order.slice(idx + 1).find(unsettled)" in advance
    assert "order.slice(0, idx).find(unsettled)" in advance
    # A verdict only advances when the server call actually settled the file.
    assert "if (queueEntry(path)?.status === 'applied') queueNavAdvance()" in src
    assert "if (queueEntry(path)?.status === 'rejected') queueNavAdvance()" in src


def test_center_apply_attributes_the_claiming_run():
    src = _src()
    assert "queueApply(path, state.reviewQueue?.runByPath?.[path])" in src
    assert "q.runByPath[f.path] = run.id" in src
