"""Monitoring collector unit tests."""

import asyncio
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
