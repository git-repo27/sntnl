"""Registry and persistence coverage for S.N.T.N.L command deck intents."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from tests.helpers.import_state import clear_fake_database_modules

clear_fake_database_modules()

import core.database as cdb
from core.database import ScheduledTask


def _session_factory(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'sntnl-intents.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    cdb.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def test_registry_defines_six_safe_command_deck_intents():
    from services.sntnl_intents import INTENTS

    assert set(INTENTS) == {
        "am-report",
        "plan-today",
        "inbox-brief",
        "wk-review",
        "metrics-pull",
        "vault-clean",
    }
    for intent_id, intent in INTENTS.items():
        assert intent.label.strip()
        assert intent.description.strip()
        assert intent.prompt.strip()
        assert 6 <= intent.max_steps <= 12
        assert intent.marker.strip()
        assert intent_id in intent.marker

    vault_prompt = INTENTS["vault-clean"].prompt.lower()
    assert "proposals only" in vault_prompt
    assert "never modify" in vault_prompt
    assert "never delete" in vault_prompt


def test_ensure_intent_task_creates_manual_agent_task_once(tmp_path):
    from services.sntnl_intents import INTENTS, ensure_intent_task

    session_factory = _session_factory(tmp_path)

    first = ensure_intent_task(session_factory, "am-report", owner="alice")
    second = ensure_intent_task(session_factory, "am-report", owner="alice")

    assert first.id == second.id
    assert first.name == "SNTNL · AM REPORT"
    assert first.owner == "alice"
    assert first.task_type == "llm"
    assert first.trigger_type == "manual"
    assert first.status == "active"
    assert first.next_run is None
    assert first.max_steps == INTENTS["am-report"].max_steps
    assert INTENTS["am-report"].marker in first.prompt

    db = session_factory()
    try:
        rows = db.query(ScheduledTask).all()
        assert len(rows) == 1
    finally:
        db.close()


def test_ensure_intent_task_is_owner_scoped(tmp_path):
    from services.sntnl_intents import ensure_intent_task

    session_factory = _session_factory(tmp_path)

    alice = ensure_intent_task(session_factory, "metrics-pull", owner="alice")
    bob = ensure_intent_task(session_factory, "metrics-pull", owner="bob")

    assert alice.id != bob.id
    db = session_factory()
    try:
        rows = db.query(ScheduledTask).order_by(ScheduledTask.owner.asc()).all()
        assert [(row.owner, row.name) for row in rows] == [
            ("alice", "SNTNL · METRICS PULL"),
            ("bob", "SNTNL · METRICS PULL"),
        ]
    finally:
        db.close()
