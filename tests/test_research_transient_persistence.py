"""Nobody-mode research stays available live without writing a report file."""

import pytest

import src.research_handler as research_module
from src.research_handler import ResearchHandler


@pytest.mark.asyncio
async def test_transient_research_never_calls_disk_save(tmp_path, monkeypatch):
    monkeypatch.setattr(research_module, "RESEARCH_DATA_DIR", tmp_path)
    handler = ResearchHandler.__new__(ResearchHandler)
    handler._active_tasks = {}

    async def fake_research(query, *args, **kwargs):
        return f"private report for {query}"

    save_calls = []
    completed = []
    monkeypatch.setattr(handler, "call_research_service", fake_research)
    monkeypatch.setattr(
        handler,
        "_save_result",
        lambda session_id, entry: save_calls.append(session_id),
    )

    handler.start_research(
        "private-research",
        "secret topic",
        "http://model.test",
        "model-a",
        hard_timeout=60,
        persist_result=False,
        on_complete=lambda *args: completed.append(args),
        owner="alice",
    )
    await handler._active_tasks["private-research"]["task"]

    assert handler.get_result("private-research") == "private report for secret topic"
    assert completed and completed[0][0] == "private-research"
    assert save_calls == []
    assert not (tmp_path / "private-research.json").exists()

    handler.clear_result("private-research")
    assert not (tmp_path / "private-research.json").exists()
