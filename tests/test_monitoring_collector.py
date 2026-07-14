"""Monitoring collector unit tests."""

import asyncio
import threading
from collections.abc import Iterator
from types import SimpleNamespace

from services.monitoring import collector as collector_mod


def test_collect_rates_from_two_fake_samples(monkeypatch):
    times: Iterator[float] = iter([1_000.0, 1_002.0])

    fake_psutil = SimpleNamespace(
        cpu_percent=lambda interval=0: 12.5,
        cpu_count=lambda logical=True: 8,
        getloadavg=lambda: (1.0, 0.5, 0.2),
        virtual_memory=lambda: SimpleNamespace(total=16_000, used=4_000, percent=25.0),
        swap_memory=lambda: SimpleNamespace(percent=33.0),
        disk_partitions=lambda all=True: [SimpleNamespace(mountpoint="/"), SimpleNamespace(mountpoint="/mnt")],
        disk_usage=lambda mountpoint: SimpleNamespace(
            total=100_000,
            used=50_000,
            free=50_000,
            percent=90.0 if mountpoint == "/" else 50.0,
        ),
        sensors_temperatures=lambda: {},
        boot_time=lambda: 100.0,
        sensors_battery=lambda: None,
    )
    fake_psutil.net_io_counters = iter(
        [
            SimpleNamespace(bytes_sent=10_000, bytes_recv=20_000),
            SimpleNamespace(bytes_sent=10_600, bytes_recv=20_900),
        ]
    ).__next__

    monkeypatch.setattr(collector_mod, "psutil", fake_psutil)
    monkeypatch.setattr(collector_mod.time, "time", lambda: next(times))

    collector = collector_mod.Collector()
    collector._available = True

    first_id = asyncio.run(collector._collect_once())
    second_id = asyncio.run(collector._collect_once())

    assert first_id == 1
    assert second_id == 2
    assert len(collector._samples) == 2

    snapshots = list(collector._samples)
    assert snapshots[0]["net"]["send_rate"] is None
    assert snapshots[1]["net"]["send_rate"] == 300.0
    assert snapshots[1]["net"]["recv_rate"] == 450.0
    assert snapshots[1]["disks"][0]["mount"] == "/"


def test_snapshot_available_false_when_psutil_missing(monkeypatch):
    monkeypatch.setattr(collector_mod, "psutil", None)
    collector = collector_mod.Collector()

    snapshot = asyncio.run(collector.snapshot())
    assert snapshot["available"] is False
    assert snapshot["sample_id"] == 0
    assert snapshot["sample"]["memory"]["total"] is None
    assert snapshot["history"] == {}


class _FakeProcess:
    def __init__(self, pid, name, cpu_reads, memory_percent):
        self.pid = pid
        self._name = name
        self._cpu_reads = iter(cpu_reads)
        self._memory_percent = memory_percent

    def oneshot(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def name(self):
        return self._name

    def cpu_percent(self, interval=0):
        assert interval == 0
        return next(self._cpu_reads)

    def memory_percent(self):
        return self._memory_percent


def test_collect_sample_primes_cpu_and_adds_temp_top_process_and_gpu(monkeypatch):
    times: Iterator[float] = iter([2_000.0])
    processes = [
        _FakeProcess(101, "python", [0.0, 48.5], 4.2),
        _FakeProcess(202, "ollama", [0.0, 22.0], 9.1),
        _FakeProcess(303, "idle", [0.0, 0.0], 1.0),
    ]
    cpu_reads = iter([0.0, 41.7])
    nvidia_calls = []

    fake_psutil = SimpleNamespace(
        cpu_percent=lambda interval=0: next(cpu_reads),
        cpu_count=lambda logical=True: 12,
        getloadavg=lambda: (1.0, 0.5, 0.2),
        virtual_memory=lambda: SimpleNamespace(total=32_000, used=12_000, percent=37.5),
        swap_memory=lambda: SimpleNamespace(percent=0.0),
        disk_partitions=lambda all=True: [],
        disk_usage=lambda mountpoint: SimpleNamespace(total=100_000, used=50_000, free=50_000, percent=50.0),
        net_io_counters=lambda: SimpleNamespace(bytes_sent=10_000, bytes_recv=20_000),
        sensors_temperatures=lambda: {
            "coretemp": [
                SimpleNamespace(label="Core 0", current=58.0),
                SimpleNamespace(label="Package id 0", current=64.3),
            ]
        },
        boot_time=lambda: 100.0,
        sensors_battery=lambda: None,
        process_iter=lambda attrs=None: list(processes),
    )

    class _Completed:
        returncode = 0
        stdout = "27, 52\n"
        stderr = ""

    def _run(argv, **kwargs):
        nvidia_calls.append((argv, kwargs))
        return _Completed()

    monkeypatch.setattr(collector_mod, "psutil", fake_psutil)
    monkeypatch.setattr(collector_mod.time, "time", lambda: next(times))
    monkeypatch.setattr(collector_mod, "shutil", SimpleNamespace(which=lambda name: "/usr/bin/nvidia-smi"), raising=False)
    monkeypatch.setattr(collector_mod, "subprocess", SimpleNamespace(run=_run), raising=False)

    collector = collector_mod.Collector()
    collector._available = True

    sample_id = asyncio.run(collector._collect_once())

    assert sample_id == 1
    sample = collector._latest
    assert sample["cpu"]["percent"] == 41.7
    assert sample["cpu"]["temp_c"] == 64.3
    assert sample["cpu_temp_c"] == 64.3
    assert sample["top_cpu"] == [
        {"pid": 101, "name": "python", "cpu_percent": 48.5, "memory_percent": 4.2},
        {"pid": 202, "name": "ollama", "cpu_percent": 22.0, "memory_percent": 9.1},
        {"pid": 303, "name": "idle", "cpu_percent": 0.0, "memory_percent": 1.0},
    ]
    assert sample["gpu"] == {"percent": 27.0, "temp_c": 52.0}
    assert nvidia_calls[0][0] == [
        "nvidia-smi",
        "--query-gpu=utilization.gpu,temperature.gpu",
        "--format=csv,noheader,nounits",
    ]
    assert nvidia_calls[0][1]["timeout"] == 3
    assert nvidia_calls[0][1]["shell"] is False


def test_async_collector_offloads_whole_sample_and_bounds_it(monkeypatch):
    collector = collector_mod.Collector(sample_timeout=0.01)
    collector._available = True
    loop_thread = None
    worker_thread = None
    started = threading.Event()
    released = threading.Event()
    finished = threading.Event()

    def _slow_sample():
        nonlocal worker_thread
        worker_thread = threading.get_ident()
        started.set()
        released.wait(timeout=0.5)
        finished.set()
        return collector._empty_sample(123.0)

    monkeypatch.setattr(collector, "_read_sample", _slow_sample)

    async def _run():
        nonlocal loop_thread
        loop_thread = threading.get_ident()
        try:
            sample_id = await collector._collect_once()
            assert sample_id == 1
            assert collector._latest["timed_out"] is True
            assert started.is_set()
            assert not finished.is_set()
        finally:
            released.set()
        deadline = asyncio.get_running_loop().time() + 0.5
        while not finished.is_set() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.001)

    asyncio.run(_run())

    assert finished.is_set()
    assert worker_thread is not None
    assert worker_thread != loop_thread
