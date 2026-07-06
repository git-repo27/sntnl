import pytest

from tui.client import ConnectionStatus, FetchResult


class FakeClient:
    base_url = "http://unit.test"

    async def get_snapshot(self):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={
                "available": True,
                "sample": {
                    "cpu": {"percent": 12.0},
                    "memory": {"percent": 44.0},
                    "disks": [{"mount": "/", "percent": 68.0}],
                    "net": {"recv_rate": 100.0, "send_rate": 50.0},
                },
                "history": {
                    "cpu_percent": [[1, 10.0], [2, 12.0]],
                    "memory_percent": [[1, 40.0], [2, 44.0]],
                },
            },
            latency_ms=12.3,
        )

    async def get_state(self):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={
                "jobs": {"active": 1, "queued": 2},
                "agent": {"active_sessions": ["sess-a"]},
                "tasks": [{"id": "task-1"}],
                "documents": [{"id": "doc-1"}],
                "providers": [{"provider": "copilot"}],
                "brain": [],
            },
            latency_ms=9.4,
        )

    async def get_intents(self):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={
                "intents": [
                    {
                        "id": "am-report",
                        "label": "AM REPORT",
                        "task_id": "task-1",
                        "last_run": {"phase": "running", "summary": "Collecting"},
                    },
                    {"id": "plan-today", "label": "PLAN TODAY", "task_id": None, "last_run": None},
                ]
            },
            latency_ms=8.0,
        )


@pytest.mark.asyncio
async def test_textual_app_run_test_mounts_both_screens(monkeypatch):
    pytest.importorskip("textual")
    from textual.widgets import DataTable, Static
    from tui.app import SntnlTuiApp

    monkeypatch.setenv("NO_COLOR", "1")
    app = SntnlTuiApp(client=FakeClient(), refresh_interval=300.0)

    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.screen.name == "vitals"
        assert "LIVE" in str(app.screen.query_one("#status-line", Static).content)
        assert "CPU 12.0%" in str(app.screen.query_one("#vitals-summary", Static).content)

        await pilot.press("2")
        await pilot.pause()
        assert app.screen.name == "state"
        assert "Jobs 1 active / 2 queued" in str(app.screen.query_one("#state-summary", Static).content)
        assert app.screen.query_one("#intents-table", DataTable).row_count == 2

        await pilot.press("1")
        await pilot.pause()
        assert app.screen.name == "vitals"
