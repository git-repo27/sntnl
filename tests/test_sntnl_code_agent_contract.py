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
    assert "meta: { skills: runSkills, run_mode: runMode }" in src


def test_skill_picker_and_mode_controls_are_keyboard_wired():
    src = _src()
    html = _CODE_HTML.read_text(encoding="utf-8")
    assert 'id="code-skill-picker"' in html
    assert 'id="code-skill-pills"' in html
    assert 'id="code-run-mode"' in html
    assert "event.key === 'Enter'" in src
    assert "event.key === 'Escape'" in src
    assert "MAX_PINNED_SKILLS = 5" in src
