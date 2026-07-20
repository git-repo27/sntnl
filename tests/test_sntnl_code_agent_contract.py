"""The CODE panel's agent run must speak the server's actual contract.

Regression for the first live agent run (2026-07-06): code.js posted FormData
to /api/chat, but that route is JSON-only and non-streaming — the panel's SSE
reader matches /api/chat_stream. chat_stream additionally rejects session ids
that don't exist server-side (SESSION_NOT_FOUND), so the panel must create a
bare session first (the same skip_validation fallback the chat compose uses)
instead of fabricating `sntnl-code-<timestamp>` ids. Neither mismatch was
reachable in tests before an LLM backend existed, so pin the contract here.
"""
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_CODE_JS = _REPO / "static" / "sntnl" / "js" / "code.js"
_CODE_HTML = _REPO / "static" / "sntnl" / "sntnl.html"


def _src() -> str:
    return _CODE_JS.read_text(encoding="utf-8")


def test_agent_run_targets_chat_stream():
    src = _src()
    assert "const CHAT_URL = '/api/chat_stream'" in src
    # The old JSON-only seam must not come back.
    assert "const CHAT_URL = '/api/chat'" not in src


def test_agent_run_creates_real_session_first():
    src = _src()
    assert "const SESSION_URL = '/api/session'" in src
    assert "skip_validation" in src
    # No fabricated session ids — the id must come from the create response.
    assert not re.search(r"sntnl-code-\$\{Date\.now\(\)\}", src)


def test_session_create_precedes_agent_fetch():
    src = _src()
    session_call = src.index("fetch(SESSION_URL")
    chat_call = src.index("fetch(CHAT_URL")
    assert session_call < chat_call


def test_agent_run_sends_skills_mode_and_history_meta():
    src = _src()
    assert "form.append('skills', JSON.stringify(runSkills))" in src
    assert "form.append('run_mode', runMode)" in src
    # Run-history meta must carry the run's configuration (field-level pins —
    # the literal's formatting is free to change).
    assert "skills: runSkills" in src
    assert "run_mode: runMode" in src
    assert "isolated: runIsolated" in src
    assert "chat_id: state.activeChat?.id || null" in src
    # Model selector rides the session-create form (server resolves model per
    # session, not per chat_stream request).
    assert "sessionForm.append('endpoint_id', runModel.endpointId)" in src
    assert "sessionForm.append('model', runModel.modelId)" in src


def test_skill_picker_and_mode_controls_are_keyboard_wired():
    src = _src()
    html = _CODE_HTML.read_text(encoding="utf-8")
    assert 'id="code-skill-picker"' in html
    assert 'id="code-skill-pills"' in html
    assert 'id="code-run-mode"' in html
    assert "event.key === 'Enter'" in src
    assert "event.key === 'Escape'" in src
    assert "MAX_PINNED_SKILLS = 5" in src


def test_isolated_run_creates_worktree_and_guards_checkpoints():
    src = _src()
    run = src[src.index("async function runAgent()") : src.index("// ── diff review")]
    assert "createRunWorktree(runRootId, runId)" in run
    assert re.search(r"if \(runIsolated\).*?else \{\s*beforeRef = await createCheckpoint", run, re.S)
    assert re.search(r"if \(runIsolated\).*?else \{\s*afterRef = await createCheckpoint", run, re.S)
    assert "form.append('workspace', workspacePath)" in run


def test_failed_isolation_aborts_before_chat_stream_fetch():
    src = _src()
    run = src[src.index("async function runAgent()") : src.index("// ── diff review")]
    failed = run.index("setStatus('ISOLATION FAILED'")
    assert failed < run.index("return;", failed) < run.index("fetch(CHAT_URL")


def test_worktree_diff_transfers_to_root():
    src = _src()
    assert "`/worktree/${encodeURIComponent(runId)}/transfer`" in src


def test_worktree_diff_hides_per_file_reject_and_relabels_discard():
    src = _src()
    assert "if (state.diffSource !== 'worktree') actions.appendChild(reject)" in src
    assert "'DISCARD WORKTREE'" in src
    assert "className = 'code-diff-error'" in src


def test_worktree_sweep_is_wired_from_panel_open():
    src = _src()
    html = _CODE_HTML.read_text(encoding="utf-8")
    opened = src[src.index("function openPanel()") : src.index("function closePanel()")]
    assert "refreshWorktreeStrip(true)" in opened
    assert "rootApi(rootId, '/worktrees')" in src
    assert 'id="code-worktree-strip"' in html
    assert 'id="code-isolated"' in html
