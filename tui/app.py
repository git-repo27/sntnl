from __future__ import annotations

import os
from collections import deque
from typing import Iterable

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Input, Static

from .client import AUTH_GUIDANCE, ConnectionStatus, FetchResult, SntnlClient
from .parsers import (
    BrainRow,
    IntentRow,
    QuoteRow,
    StateSummary,
    Vitals,
    parse_brain_results,
    parse_intents,
    parse_quotes,
    parse_snapshot,
    parse_state,
)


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


def _fmt_price(value: float | None) -> str:
    return "-" if value is None else f"{value:,.2f}"


def _fmt_delta(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2f}%"


def _delta_cell(value: float | None, *, no_color: bool) -> str | Text:
    rendered = _fmt_delta(value)
    if no_color or value is None:
        return rendered
    if value > 0:
        return Text(rendered, style="green")
    if value < 0:
        return Text(rendered, style="red")
    return rendered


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


def render_quote_chart(history: dict[str, deque[float]], *, no_color: bool) -> str:
    series = [(symbol, list(values)) for symbol, values in history.items() if len(values) > 1]
    if not series:
        return "Awaiting quote history"
    try:
        import plotext as plt

        plt.clear_figure()
        if no_color and hasattr(plt, "colorless"):
            plt.colorless()
        plt.plotsize(64, 8)
        for symbol, values in series[:3]:
            plt.plot(list(range(len(values))), values, label=symbol)
        if hasattr(plt, "build"):
            rendered = plt.build()
            if isinstance(rendered, str) and rendered.strip():
                return rendered
    except Exception:
        pass
    return "\n".join(f"{symbol} {_ascii_spark(values)}" for symbol, values in series[:3])


class StatusLine(Static):
    DEFAULT_CSS = """
    StatusLine {
        dock: top;
        height: 1;
        content-align: left middle;
    }
    """


class BrainSearchInput(Input):
    async def on_key(self, event: events.Key) -> None:
        nav_actions = {
            "1": self.app.action_show_vitals,
            "2": self.app.action_show_state,
            "3": self.app.action_show_brain,
            "4": self.app.action_show_market,
        }
        if event.key in nav_actions:
            event.prevent_default()
            event.stop()
            await nav_actions[event.key]()
            return
        if event.key == "escape":
            event.prevent_default()
            event.stop()
            await self.screen.action_clear_search()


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


class BrainScreen(Screen):
    BINDINGS = [Binding("escape", "clear_search", "Clear", show=False)]

    def compose(self) -> ComposeResult:
        yield StatusLine("OFFLINE | 0 ms |", id="status-line")
        yield BrainSearchInput(placeholder="Search Second Brain", id="brain-search")
        yield Static("No query", id="brain-summary")
        table = DataTable(id="brain-results")
        table.cursor_type = "row"
        yield table
        yield Footer()

    async def on_mount(self) -> None:
        await self.app.refresh_brain()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "brain-search":
            await self.app.refresh_brain()

    async def action_clear_search(self) -> None:
        search = self.query_one("#brain-search", Input)
        search.value = ""
        self.query_one("#brain-summary", Static).update("No query")
        table = self.query_one("#brain-results", DataTable)
        table.clear(columns=True)
        table.add_columns("Kind", "Title", "Snippet", "Link")


class MarketScreen(Screen):
    BINDINGS = [Binding("b", "queue_brief", "Brief", show=False)]

    def compose(self) -> ComposeResult:
        yield StatusLine("OFFLINE | 0 ms |", id="status-line")
        yield Static("Loading market", id="market-summary")
        table = DataTable(id="quotes-table")
        table.cursor_type = "row"
        yield table
        yield Static("", id="market-chart")
        yield Static("", id="brief-message")
        yield Footer()

    async def on_mount(self) -> None:
        await self.app.refresh_market()

    async def action_queue_brief(self) -> None:
        await self.app.queue_brief()


class SntnlTuiApp(App[None]):
    CSS = """
    Screen {
        layout: vertical;
    }

    #vitals-summary, #state-summary, #brain-summary, #market-summary, #brief-message {
        height: auto;
        padding: 1 2;
    }

    #brain-search {
        margin: 1 2 0 2;
    }

    #vitals-chart {
        height: 1fr;
        padding: 0 2;
    }

    #market-chart {
        height: 10;
        padding: 0 2;
    }

    DataTable {
        height: 1fr;
    }
    """

    BINDINGS = [
        Binding("1", "show_vitals", "VITALS", priority=True),
        Binding("2", "show_state", "STATE", priority=True),
        Binding("3", "show_brain", "BRAIN", priority=True),
        Binding("4", "show_market", "MARKET", priority=True),
        Binding("r", "refresh", "refresh"),
        Binding("q", "quit", "quit"),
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
        self.quote_history: dict[str, deque[float]] = {}

    async def on_mount(self) -> None:
        self.install_screen(VitalsScreen(name="vitals"), name="vitals")
        self.install_screen(StateScreen(name="state"), name="state")
        self.install_screen(BrainScreen(name="brain"), name="brain")
        self.install_screen(MarketScreen(name="market"), name="market")
        await self.push_screen("vitals")
        self.set_interval(self.refresh_interval, self.refresh_current)

    async def action_show_vitals(self) -> None:
        self.switch_screen("vitals")
        self.call_after_refresh(self.refresh_vitals)

    async def action_show_state(self) -> None:
        self.switch_screen("state")
        self.call_after_refresh(self.refresh_state)

    async def action_show_brain(self) -> None:
        self.switch_screen("brain")
        self.call_after_refresh(self.refresh_brain)

    async def action_show_market(self) -> None:
        self.switch_screen("market")
        self.call_after_refresh(self.refresh_market)

    async def action_refresh(self) -> None:
        await self.refresh_current()

    async def refresh_current(self) -> None:
        if self.screen.name == "state":
            await self.refresh_state()
        elif self.screen.name == "brain":
            await self.refresh_brain()
        elif self.screen.name == "market":
            await self.refresh_market()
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

    def _update_brain(self, rows: list[BrainRow]) -> None:
        summary = "No results" if not rows else f"{len(rows)} result{'s' if len(rows) != 1 else ''}"
        self.screen.query_one("#brain-summary", Static).update(summary)
        table = self.screen.query_one("#brain-results", DataTable)
        table.clear(columns=True)
        table.add_columns("Kind", "Title", "Snippet", "Link")
        for row in rows:
            table.add_row(row.kind_chip, row.title, row.snippet, row.link or "-")

    def _update_market(self, quotes: list[QuoteRow]) -> None:
        for quote in quotes:
            if quote.latest_price is None:
                continue
            self.quote_history.setdefault(quote.symbol, deque(maxlen=60)).append(quote.latest_price)

        self.screen.query_one("#market-summary", Static).update(
            "No quotes" if not quotes else f"{len(quotes)} quote{'s' if len(quotes) != 1 else ''}"
        )
        table = self.screen.query_one("#quotes-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Symbol", "Last", "Prev", "Change", "Error")
        for quote in quotes:
            table.add_row(
                quote.symbol,
                _fmt_price(quote.latest_price),
                _fmt_price(quote.prev_close),
                _delta_cell(quote.delta_pct, no_color=self.no_color),
                quote.error,
            )
        self.screen.query_one("#market-chart", Static).update(render_quote_chart(self.quote_history, no_color=self.no_color))

    def _set_brief_message(self, message: str) -> None:
        self.last_message = message
        try:
            self.screen.query_one("#brief-message", Static).update(message)
        except Exception:
            pass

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

    async def refresh_brain(self) -> None:
        search = self.screen.query_one("#brain-search", Input)
        query = search.value.strip()
        if not query:
            self.screen.query_one("#brain-summary", Static).update("No query")
            table = self.screen.query_one("#brain-results", DataTable)
            table.clear(columns=True)
            table.add_columns("Kind", "Title", "Snippet", "Link")
            return

        result = await self.client.search_brain(query)
        self._set_status(result)
        if result.status is not ConnectionStatus.LIVE:
            self.screen.query_one("#brain-summary", Static).update(result.message or result.status.value)
            table = self.screen.query_one("#brain-results", DataTable)
            table.clear(columns=True)
            return
        self._update_brain(parse_brain_results(result.data))

    async def refresh_market(self) -> None:
        result = await self.client.get_market_quotes()
        self._set_status(result)
        if result.status is not ConnectionStatus.LIVE:
            self.screen.query_one("#market-summary", Static).update(result.message or result.status.value)
            table = self.screen.query_one("#quotes-table", DataTable)
            table.clear(columns=True)
            self.screen.query_one("#market-chart", Static).update("")
            return
        self._update_market(parse_quotes(result.data))

    async def queue_brief(self) -> None:
        result = await self.client.run_brief()
        self._set_status(result)
        if result.status is ConnectionStatus.LIVE:
            message = "BRIEF QUEUED — lands in the Second Brain"
            self._set_brief_message(message)
            try:
                self.notify(message)
            except Exception:
                pass
            return

        message = f"BRIEF FAILED: {result.message or result.status.value}"
        self._set_brief_message(message)
        try:
            self.notify(message, severity="error")
        except Exception:
            pass
