"""System metrics collector for monitoring APIs."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections import deque
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any, Deque

try:
    import psutil
except ImportError:  # pragma: no cover - exercised by injected mocks in tests
    psutil = None

from services.monitoring import system_metrics

SAMPLE_TIMEOUT_SECONDS = 5.0


class Collector:
    """Collect host metrics on a cadence, and expose a compact stream/snapshot view."""

    def __init__(
        self,
        *,
        sample_interval: float = 2.0,
        history_size: int = 120,
        idle_timeout: float = 60.0,
        sample_timeout: float = SAMPLE_TIMEOUT_SECONDS,
    ):
        self.sample_interval = sample_interval
        self.history_size = max(1, int(history_size))
        self.idle_timeout = idle_timeout
        self.sample_timeout = max(0.001, float(sample_timeout))
        self._available = psutil is not None

        self._samples: Deque[dict[str, Any]] = deque(maxlen=self.history_size)
        self._sample_id = 0
        self._latest: dict[str, Any] | None = None
        self._running_task: asyncio.Task[None] | None = None
        self._condition = asyncio.Condition()
        self._sample_lock = asyncio.Lock()
        self._subscribers = 0
        self._idle_started_at = None
        self._prev_net: tuple[int, int] | None = None
        self._prev_net_ts = None
        if self._available:
            system_metrics.prime_cpu_percent(psutil)
            system_metrics.prime_process_cpu_percent(psutil)

    @property
    def available(self) -> bool:
        """Whether `psutil` is importable and metrics can be sampled."""
        return self._available

    @property
    def sample_count(self) -> int:
        """Latest sample identifier, useful for stream back-pressure."""
        return self._sample_id

    def _empty_sample(self, at: float) -> dict[str, Any]:
        return {
            "timestamp": at,
            "cpu": {
                "percent": None,
                "core_count": None,
                "temp_c": None,
            },
            "cpu_temp_c": None,
            "load_avg": None,
            "memory": {
                "total": None,
                "used": None,
                "percent": None,
            },
            "swap": {
                "percent": None,
            },
            "disks": [],
            "net": {
                "bytes_sent": None,
                "bytes_recv": None,
                "send_rate": None,
                "recv_rate": None,
            },
            "top_cpu": [],
            "gpu": {
                "percent": None,
                "temp_c": None,
            },
        }

    def _read_optional_int(self, value: Any) -> int | None:
        try:
            if value is None:
                return None
            as_int = int(value)
        except (TypeError, ValueError):
            return None
        return as_int if as_int >= 0 else 0

    def _read_optional_float(self, value: Any) -> float | None:
        try:
            if value is None:
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    def _read_sample(self) -> dict[str, Any]:
        if not self._available:
            return self._empty_sample(time.time())

        now = time.time()
        sample: dict[str, Any] = self._empty_sample(now)

        try:
            sample["cpu"]["percent"] = self._read_optional_float(psutil.cpu_percent(interval=0))
        except Exception:
            sample["cpu"]["percent"] = None

        try:
            core_count = psutil.cpu_count(logical=True)
            sample["cpu"]["core_count"] = self._read_optional_int(core_count)
        except Exception:
            sample["cpu"]["core_count"] = None

        try:
            sample["load_avg"] = self._read_optional_float(psutil.getloadavg()[0])
        except Exception:
            sample["load_avg"] = None

        try:
            mem = psutil.virtual_memory()
            sample["memory"]["total"] = self._read_optional_int(mem.total)
            sample["memory"]["used"] = self._read_optional_int(mem.used)
            sample["memory"]["percent"] = self._read_optional_float(mem.percent)
        except Exception:
            sample["memory"]["total"] = None
            sample["memory"]["used"] = None
            sample["memory"]["percent"] = None

        sample["top_cpu"] = system_metrics.top_cpu_processes(psutil, limit=5)
        sample["gpu"] = system_metrics.gpu_metrics(which=shutil.which, run=subprocess.run)

        try:
            sample["swap"]["percent"] = self._read_optional_float(psutil.swap_memory().percent)
        except Exception:
            sample["swap"]["percent"] = None

        disks = []
        try:
            root_included = False
            for part in psutil.disk_partitions(all=True):
                mount = (part.mountpoint or "").strip()
                if not mount:
                    continue
                if mount == "/":
                    root_included = True
                try:
                    usage = psutil.disk_usage(mount)
                except Exception:
                    continue
                usage_percent = self._read_optional_float(usage.percent)
                if usage_percent is None:
                    continue
                if mount == "/" or usage_percent >= 85.0:
                    disks.append(
                        {
                            "mount": mount,
                            "percent": usage_percent,
                            "free": self._read_optional_int(usage.free),
                            "total": self._read_optional_int(usage.total),
                            "used": self._read_optional_int(usage.used),
                        }
                    )
            if not root_included:
                usage = psutil.disk_usage("/")
                usage_percent = self._read_optional_float(usage.percent)
                if usage_percent is not None:
                    disks.append(
                        {
                            "mount": "/",
                            "percent": usage_percent,
                            "free": self._read_optional_int(usage.free),
                            "total": self._read_optional_int(usage.total),
                            "used": self._read_optional_int(usage.used),
                        }
                    )
        except Exception:
            pass
        sample["disks"] = disks

        try:
            counters = psutil.net_io_counters()
            bytes_sent = self._read_optional_int(counters.bytes_sent)
            bytes_recv = self._read_optional_int(counters.bytes_recv)
            sample["net"]["bytes_sent"] = bytes_sent
            sample["net"]["bytes_recv"] = bytes_recv

            if (
                self._prev_net is not None
                and self._prev_net_ts is not None
                and bytes_sent is not None
                and bytes_recv is not None
            ):
                dt = now - self._prev_net_ts
                if dt > 0:
                    prev_sent, prev_recv = self._prev_net
                    sent_delta = bytes_sent - prev_sent
                    recv_delta = bytes_recv - prev_recv
                    if sent_delta >= 0:
                        sample["net"]["send_rate"] = sent_delta / dt
                    if recv_delta >= 0:
                        sample["net"]["recv_rate"] = recv_delta / dt
        except Exception:
            sample["net"]["bytes_sent"] = None
            sample["net"]["bytes_recv"] = None
            bytes_sent = None
            bytes_recv = None

        if bytes_sent is not None and bytes_recv is not None:
            self._prev_net = (bytes_sent, bytes_recv)
            self._prev_net_ts = now

        try:
            raw_temps = psutil.sensors_temperatures()
        except Exception:
            raw_temps = None
        if isinstance(raw_temps, Mapping):
            temps = {}
            for family, entries in raw_temps.items():
                max_temp = None
                for entry in entries or []:
                    value = self._read_optional_float(getattr(entry, "current", None))
                    if value is None:
                        continue
                    if max_temp is None or value > max_temp:
                        max_temp = value
                if max_temp is not None:
                    temps[family] = max_temp
            if temps:
                sample["temperatures"] = temps
            cpu_temp = system_metrics.cpu_temp_c_from_raw(raw_temps)
            sample["cpu"]["temp_c"] = cpu_temp
            sample["cpu_temp_c"] = cpu_temp

        try:
            uptime = now - self._read_optional_float(psutil.boot_time())
            if uptime is not None and uptime >= 0:
                sample["uptime_seconds"] = uptime
        except Exception:
            pass

        try:
            battery = psutil.sensors_battery()
            if battery is not None:
                percent = self._read_optional_float(battery.percent)
                plugged = bool(getattr(battery, "power_plugged", False))
                if percent is not None:
                    sample["battery"] = {
                        "percent": percent,
                        "plugged": plugged,
                    }
        except Exception:
            pass

        return sample

    async def _collect_once(self) -> int:
        """Take one sample and notify all awaiters."""
        if not self._available:
            return self._sample_id
        state = {"started": False}

        async def _read_in_worker():
            async with self._sample_lock:
                state["started"] = True
                return await asyncio.to_thread(self._read_sample)

        read_task = asyncio.create_task(_read_in_worker())
        try:
            # psutil sampling touches procfs/sysfs and the GPU branch runs
            # nvidia-smi. Keep the entire snapshot off the event loop; the
            # subprocess has its own 3s timeout and this outer bound prevents
            # any other unusually slow source from stalling a request.
            sample = await asyncio.wait_for(
                asyncio.shield(read_task),
                timeout=self.sample_timeout,
            )
        except asyncio.TimeoutError:
            if not state["started"]:
                read_task.cancel()

            def _consume_result(task: asyncio.Task) -> None:
                try:
                    task.result()
                except BaseException:
                    pass

            read_task.add_done_callback(_consume_result)
            sample = self._empty_sample(time.time())
            sample["timed_out"] = True
        except asyncio.CancelledError:
            if not state["started"]:
                read_task.cancel()

            def _consume_cancelled_result(task: asyncio.Task) -> None:
                try:
                    task.result()
                except BaseException:
                    pass

            read_task.add_done_callback(_consume_cancelled_result)
            raise
        async with self._condition:
            self._sample_id += 1
            self._latest = sample
            self._samples.append(sample)
            self._condition.notify_all()
            return self._sample_id

    async def _run(self):
        try:
            while True:
                await self._collect_once()

                async with self._condition:
                    if self._subscribers == 0:
                        now = time.monotonic()
                        if self._idle_started_at is None:
                            self._idle_started_at = now
                        elif now - self._idle_started_at >= self.idle_timeout:
                            break
                    else:
                        self._idle_started_at = None

                await asyncio.sleep(self.sample_interval)
        finally:
            async with self._condition:
                self._running_task = None

    async def start(self) -> None:
        """Start background sampling if possible."""
        if not self._available:
            return
        async with self._condition:
            if self._running_task is None or self._running_task.done():
                self._running_task = asyncio.create_task(self._run())

    async def subscribe(self) -> int:
        """Register a stream consumer and return the latest sample id."""
        await self.start()
        async with self._condition:
            self._subscribers += 1
            self._idle_started_at = None
            return self._sample_id

    async def unsubscribe(self) -> None:
        """Drop a consumer and allow the background task to become idle."""
        async with self._condition:
            if self._subscribers > 0:
                self._subscribers -= 1
            if self._subscribers == 0:
                self._idle_started_at = time.monotonic()

    async def wait_for_new_sample(
        self,
        last_sample_id: int,
        *,
        timeout: float | None = None,
    ) -> int | None:
        """Wait until a sample newer than `last_sample_id` is ready."""
        if timeout is None:
            timeout = self.sample_interval
        deadline = time.monotonic() + timeout
        while True:
            async with self._condition:
                if self._sample_id > last_sample_id:
                    return self._sample_id
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                try:
                    await asyncio.wait_for(self._condition.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    return None

    async def refresh_if_stale(self) -> None:
        """Collect immediately if no sample exists or the last sample is stale."""
        if not self._available:
            return
        now = time.time()
        async with self._condition:
            latest = self._latest
            if latest is None:
                should_sample = True
            else:
                latest_ts = self._read_optional_float(latest.get("timestamp")) or 0.0
                should_sample = now - latest_ts >= self.sample_interval
        if should_sample:
            await self._collect_once()

    def _metric_series_name(self, metric: str, mount: str | None = None) -> str:
        if mount is None:
            return metric
        safe = mount.replace("/", "_").strip("_")
        if not safe:
            safe = "root"
        return f"{metric}_{safe}"

    def _build_history(self, samples: Iterable[dict[str, Any]]) -> dict[str, list[list[float]]]:
        history: dict[str, list[list[float]]] = {}

        def _add(name: str, value: Any, *, ts: float):
            as_float = self._read_optional_float(value)
            if as_float is None:
                return
            history.setdefault(name, []).append([ts, as_float])

        for sample in samples:
            ts = self._read_optional_float(sample.get("timestamp"))
            if ts is None:
                continue

            cpu = sample.get("cpu", {}) or {}
            _add("cpu_percent", cpu.get("percent"), ts=ts)
            _add("cpu_cores", cpu.get("core_count"), ts=ts)
            _add("cpu_temp_c", cpu.get("temp_c"), ts=ts)
            _add("load_avg_1m", sample.get("load_avg"), ts=ts)
            memory = sample.get("memory", {}) or {}
            _add("memory_total", memory.get("total"), ts=ts)
            _add("memory_used", memory.get("used"), ts=ts)
            _add("memory_percent", memory.get("percent"), ts=ts)
            _add("swap_percent", (sample.get("swap") or {}).get("percent"), ts=ts)

            net = sample.get("net", {}) or {}
            _add("bytes_sent", net.get("bytes_sent"), ts=ts)
            _add("bytes_recv", net.get("bytes_recv"), ts=ts)
            _add("bytes_send_rate", net.get("send_rate"), ts=ts)
            _add("bytes_recv_rate", net.get("recv_rate"), ts=ts)

            uptime = sample.get("uptime_seconds")
            _add("uptime_seconds", uptime, ts=ts)

            battery = sample.get("battery")
            if isinstance(battery, Mapping):
                _add("battery_percent", battery.get("percent"), ts=ts)
                plugged = battery.get("plugged")
                if isinstance(plugged, bool):
                    history.setdefault("battery_plugged", []).append([ts, 1.0 if plugged else 0.0])

            for disk in sample.get("disks", []) or []:
                mount = (disk.get("mount") or "").strip()
                _add(self._metric_series_name("disk_percent", mount), disk.get("percent"), ts=ts)
                _add(self._metric_series_name("disk_free", mount), disk.get("free"), ts=ts)

            temperatures = sample.get("temperatures")
            if isinstance(temperatures, Mapping):
                for family, value in temperatures.items():
                    _add(self._metric_series_name("temp", family), value, ts=ts)

            gpu = sample.get("gpu")
            if isinstance(gpu, Mapping):
                _add("gpu_percent", gpu.get("percent"), ts=ts)
                _add("gpu_temp_c", gpu.get("temp_c"), ts=ts)

        return history

    async def snapshot(self) -> dict[str, Any]:
        """Return the latest sample with compact history arrays."""
        await self.refresh_if_stale()
        async with self._condition:
            sample = deepcopy(self._latest) if self._latest is not None else None
            samples = list(self._samples)
            sample_id = self._sample_id
        if sample is None:
            sample = self._empty_sample(time.time())
        return {
            "available": self._available,
            "sample_id": sample_id,
            "sample": sample,
            "history": self._build_history(samples),
        }
