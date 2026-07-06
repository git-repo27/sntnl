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

    async def search_brain(self, query):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={
                "query": query,
                "results": [
                    {
                        "kind": "note",
                        "id": "note-1",
                        "title": "Ops note",
                        "snippet": "Remember the deploy window",
                        "link": "/notes",
                    }
                ],
            },
            latency_ms=7.0,
        )

    async def get_market_quotes(self):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={
                "quotes": [
                    {
                        "symbol": "AAPL",
                        "latest": {"c": 210.25, "t": 1_756_000_000},
                        "prev_close": 200.0,
                        "delta_pct": 5.125,
                    },
                    {
                        "symbol": "MSFT",
                        "latest": {"c": 410.5, "t": 1_756_000_000},
                        "prev_close": 420.5,
                        "delta_pct": -2.378,
                    },
                ]
            },
            latency_ms=11.0,
        )

    async def run_brief(self):
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data={"status": "ok", "note_id": "note-1"},
            latency_ms=10.0,
        )


@pytest.mark.asyncio
async def test_textual_app_run_test_mounts_all_four_screens(monkeypatch):
    pytest.importorskip("textual")
    from textual.widgets import DataTable, Input, Static
    from tui.app import SntnlTuiApp

    monkeypatch.setenv("NO_COLOR", "1")
    app = SntnlTuiApp(client=FakeClient(), refresh_interval=300.0)

    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.is_screen_installed("vitals")
        assert app.is_screen_installed("state")
        assert app.is_screen_installed("brain")
        assert app.is_screen_installed("market")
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

        await pilot.press("3")
        await pilot.pause()
        assert app.screen.name == "brain"
        app.screen.query_one("#brain-search", Input).value = "ops"
        await app.refresh_brain()
        assert app.screen.query_one("#brain-results", DataTable).row_count == 1

        await pilot.press("4")
        await pilot.pause()
        assert app.screen.name == "market"
        assert app.screen.query_one("#quotes-table", DataTable).row_count == 2
        await pilot.press("b")
        await pilot.pause()
        assert "BRIEF QUEUED" in app.last_message
