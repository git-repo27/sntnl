from tui.parsers import (
    parse_brain_results,
    parse_intents,
    parse_quotes,
    parse_snapshot,
    parse_state,
    phase_badge,
)


def test_parse_snapshot_extracts_vitals_and_history():
    payload = {
        "available": True,
        "sample": {
            "cpu": {"percent": 12.5},
            "memory": {"percent": 52.25, "used": 8_000_000_000, "total": 16_000_000_000},
            "disks": [{"mount": "/", "percent": 71.2}],
            "net": {"recv_rate": 2048.0, "send_rate": 512.0},
        },
        "history": {
            "cpu_percent": [[1.0, 10.0], [2.0, 12.5]],
            "memory_percent": [[1.0, 50.0], [2.0, 52.25]],
        },
    }

    vitals = parse_snapshot(payload)

    assert vitals.available is True
    assert vitals.cpu_percent == 12.5
    assert vitals.memory_percent == 52.25
    assert vitals.disk_percent == 71.2
    assert vitals.net_recv_rate == 2048.0
    assert vitals.net_send_rate == 512.0
    assert vitals.cpu_history == [10.0, 12.5]
    assert vitals.memory_history == [50.0, 52.25]


def test_parse_state_summarizes_dashboard_payload():
    payload = {
        "jobs": {"active": 2, "queued": 1},
        "agent": {"active_sessions": ["a", "b"]},
        "tasks": [{"id": "t1"}, {"id": "t2"}],
        "documents": [{"id": "d1"}],
        "providers": [{"provider": "copilot"}, {"provider": "calendar"}],
        "brain": [{"kind": "note"}],
    }

    state = parse_state(payload)

    assert state.active_jobs == 2
    assert state.queued_jobs == 1
    assert state.active_sessions == 2
    assert state.task_count == 2
    assert state.document_count == 1
    assert state.provider_count == 2
    assert state.brain_count == 1


def test_parse_intents_normalizes_phase_badges():
    payload = {
        "intents": [
            {
                "id": "am-report",
                "label": "AM REPORT",
                "task_id": "task-1",
                "last_run": {"phase": "running", "summary": "Collecting"},
            },
            {"id": "plan-today", "label": "PLAN TODAY", "task_id": None, "last_run": None},
        ]
    }

    rows = parse_intents(payload)

    assert rows[0].id == "am-report"
    assert rows[0].phase == "running"
    assert rows[0].phase_badge == "[RUNNING]"
    assert rows[0].summary == "Collecting"
    assert rows[1].phase == "idle"
    assert rows[1].phase_badge == "[IDLE]"
    assert phase_badge("success") == "[DONE]"
    assert phase_badge("failed") == "[FAILED]"


def test_parse_brain_results_keeps_rows_read_only_and_text_safe():
    payload = {
        "query": "ops",
        "results": [
            {
                "kind": "note",
                "id": "n1",
                "title": "Ops note",
                "snippet": "Runbook entry",
                "link": "/notes",
                "score": 0.91,
            },
            {"kind": "memory", "id": "m1", "title": "", "link": "/memory"},
            "bad-row",
        ],
    }

    rows = parse_brain_results(payload)

    assert [row.kind_chip for row in rows] == ["[NOTE]", "[MEMORY]"]
    assert rows[0].title == "Ops note"
    assert rows[0].snippet == "Runbook entry"
    assert rows[0].link == "/notes"
    assert rows[1].title == "Untitled"
    assert rows[1].snippet == ""


def test_parse_quotes_extracts_latest_price_and_delta():
    payload = {
        "quotes": [
            {
                "symbol": "AAPL",
                "latest": {"c": 210.25, "t": 1_756_000_000},
                "prev_close": 200.0,
                "delta_pct": 5.125,
            },
            {"symbol": "MSFT", "latest": None, "error": "provider down"},
            "bad-row",
        ]
    }

    quotes = parse_quotes(payload)

    assert quotes[0].symbol == "AAPL"
    assert quotes[0].latest_price == 210.25
    assert quotes[0].prev_close == 200.0
    assert quotes[0].delta_pct == 5.125
    assert quotes[0].error == ""
    assert quotes[1].symbol == "MSFT"
    assert quotes[1].latest_price is None
    assert quotes[1].error == "provider down"
