from __future__ import annotations

import os
from typing import Iterable

from textual.app import App, ComposeResult
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from .client import AUTH_GUIDANCE, ConnectionStatus, FetchResult, SntnlClient
from .parsers import IntentRow, StateSummary, Vitals, parse_intents, parse_snapshot, parse_state


def _fmt_percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


def _fmt_rate(value: float | None) -> str:
    if value is None:
        return "n/a"
    units = ["B/s", "KB/s", "MB/s", "GB/s"]
    current = float(value)
    for unit in units:
        if abs(current) < 1024.0 or unit == units[-1]:
            return f"{current:.1f} {unit}"
        current /= 1024.0
    return f"{current:.1f} B/s"


def _ascii_spark(values: Iterable[float]) -> str:
    points = list(values)[-60:]
    if not points:
        return "n/a"
    blocks = "._:-=+*#"
    lo = min(points)
    hi = max(points)
    span = hi - lo
    if span <= 0:
        return blocks[0] * len(points)
    return "".join(blocks[min(len(blocks) - 1, int(((value - lo) / span) * (len(blocks) - 1)))] for value in points)


def render_sparklines(vitals: Vitals, *, no_color: bool) -> str:
    try:
        import plotext as plt

        plt.clear_figure()
        if no_color and hasattr(plt, "colorless"):
            plt.colorless()
        plt.plotsize(64, 10)
        plt.ylim(0, 100)
        if vitals.cpu_history:
            plt.plot(list(range(len(vitals.cpu_history))), vitals.cpu_history, label="cpu")
        if vitals.memory_history:
            plt.plot(list(range(len(vitals.memory_history))), vitals.memory_history, label="mem")
        if hasattr(plt, "build"):
            rendered = plt.build()
            if isinstance(rendered, str) and rendered.strip():
                return rendered
    except Exception:
        pass
    return "\n".join(
        [
            f"CPU {_ascii_spark(vitals.cpu_history)}",
            f"MEM {_ascii_spark(vitals.memory_history)}",
        ]
    )


class StatusLine(Static):
    DEFAULT_CSS = """
    StatusLine {
        dock: top;
        height: 1;
        content-align: left middle;
    }
    """


class VitalsScreen(Screen):
    def compose(self) -> ComposeResult:
        yield StatusLine("OFFLINE | 0 ms |", id="status-line")
        yield Static("Loading vitals", id="vitals-summary")
        yield Static("", id="vitals-chart")
        yield Footer()

    async def on_mount(self) -> None:
        await self.app.refresh_vitals()


class StateScreen(Screen):
    def compose(self) -> ComposeResult:
        yield StatusLine("OFFLINE | 0 ms |", id="status-line")
        yield Static("Loading state", id="state-summary")
        table = DataTable(id="intents-table")
        table.cursor_type = "row"
        yield table
        yield Footer()

    async def on_mount(self) -> None:
        await self.app.refresh_state()


class SntnlTuiApp(App[None]):
    CSS = """
    Screen {
        layout: vertical;
    }

    #vitals-summary, #state-summary {
        height: auto;
        padding: 1 2;
    }

    #vitals-chart {
        height: 1fr;
        padding: 0 2;
    }

    DataTable {
        height: 1fr;
    }
    """

    BINDINGS = [
        ("1", "show_vitals", "Vitals"),
        ("2", "show_state", "State"),
        ("r", "refresh", "Refresh"),
        ("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        *,
        client: SntnlClient | None = None,
        refresh_interval: float = 3.0,
    ):
        super().__init__()
        self.client = client or SntnlClient()
        self.refresh_interval = refresh_interval
        self.no_color = bool(os.getenv("NO_COLOR"))
        self.connection_status = ConnectionStatus.OFFLINE
        self.last_latency_ms = 0.0
        self.last_message = ""

    async def on_mount(self) -> None:
        self.install_screen(VitalsScreen(name="vitals"), name="vitals")
        self.install_screen(StateScreen(name="state"), name="state")
        await self.push_screen("vitals")
        self.set_interval(self.refresh_interval, self.refresh_current)

    async def action_show_vitals(self) -> None:
        self.switch_screen("vitals")
        self.call_after_refresh(self.refresh_vitals)

    async def action_show_state(self) -> None:
        self.switch_screen("state")
        self.call_after_refresh(self.refresh_state)

    async def action_refresh(self) -> None:
        await self.refresh_current()

    async def refresh_current(self) -> None:
        if self.screen.name == "state":
            await self.refresh_state()
        else:
            await self.refresh_vitals()

    def _set_status(self, result: FetchResult) -> None:
        self.connection_status = result.status
        self.last_latency_ms = result.latency_ms
        self.last_message = result.message
        bits = [
            result.status.value,
            f"{result.latency_ms:.0f} ms",
            self.client.base_url,
        ]
        if result.status is ConnectionStatus.OFFLINE and result.retry_after_s:
            bits.append(f"retry {result.retry_after_s:.1f}s")
        if result.status is ConnectionStatus.AUTH_NEEDED:
            bits.append(AUTH_GUIDANCE)
        text = " | ".join(bits)
        try:
            widgets = self.screen.query("#status-line")
        except Exception:
            return
        for widget in widgets:
            widget.update(text)

    def _update_vitals(self, vitals: Vitals) -> None:
        summary = (
            f"CPU {_fmt_percent(vitals.cpu_percent)}   "
            f"MEM {_fmt_percent(vitals.memory_percent)}   "
            f"DISK {_fmt_percent(vitals.disk_percent)}   "
            f"NET down {_fmt_rate(vitals.net_recv_rate)} / up {_fmt_rate(vitals.net_send_rate)}"
        )
        self.screen.query_one("#vitals-summary", Static).update(summary)
        self.screen.query_one("#vitals-chart", Static).update(render_sparklines(vitals, no_color=self.no_color))

    def _update_state(self, state: StateSummary, intents: list[IntentRow]) -> None:
        self.screen.query_one("#state-summary", Static).update(
            "   ".join(
                [
                    f"Jobs {state.active_jobs} active / {state.queued_jobs} queued",
                    f"Sessions {state.active_sessions}",
                    f"Tasks {state.task_count}",
                    f"Docs {state.document_count}",
                    f"Providers {state.provider_count}",
                    f"Brain {state.brain_count}",
                ]
            )
        )
        table = self.screen.query_one("#intents-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Intent", "Phase", "Task", "Summary")
        for row in intents:
            table.add_row(row.label, row.phase_badge, row.task_id or "-", row.summary)

    async def refresh_vitals(self) -> None:
        result = await self.client.get_snapshot()
        self._set_status(result)
        if result.status is not ConnectionStatus.LIVE:
            self.screen.query_one("#vitals-summary", Static).update(result.message or result.status.value)
            self.screen.query_one("#vitals-chart", Static).update("")
            return
        self._update_vitals(parse_snapshot(result.data))

    async def refresh_state(self) -> None:
        state_result = await self.client.get_state()
        self._set_status(state_result)
        if state_result.status is not ConnectionStatus.LIVE:
            self.screen.query_one("#state-summary", Static).update(state_result.message or state_result.status.value)
            table = self.screen.query_one("#intents-table", DataTable)
            table.clear(columns=True)
            return

        intents_result = await self.client.get_intents()
        self._set_status(intents_result)
        intents = parse_intents(intents_result.data) if intents_result.status is ConnectionStatus.LIVE else []
        self._update_state(parse_state(state_result.data), intents)
