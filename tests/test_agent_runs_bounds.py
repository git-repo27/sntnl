"""Bounded-memory contracts for detached agent-run replay."""

import asyncio
import contextlib
import json

import pytest

from src import agent_runs


def _event(event_type, **fields):
    return f"data: {json.dumps({'type': event_type, **fields})}\n\n"


def _delta(content, **fields):
    return f"data: {json.dumps({'delta': content, **fields})}\n\n"


def _payload(event):
    line = next(line for line in event.splitlines() if line.startswith("data:"))
    value = line[5:].strip()
    return value if value == "[DONE]" else json.loads(value)


def _assert_no_orphan_document_delta(run):
    for index, (event_type, doc_key) in enumerate(
        zip(run.buffer_event_types, run.buffer_doc_keys)
    ):
        if event_type != "doc_stream_delta":
            continue
        assert any(
            earlier_type == "doc_stream_open" and earlier_key == doc_key
            for earlier_type, earlier_key in zip(
                run.buffer_event_types[:index],
                run.buffer_doc_keys[:index],
            )
        ), f"orphan replay delta for {doc_key}"


async def _discard_run(session_id, run):
    if run.task and not run.task.done():
        run.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await run.task
    if run.evict_task and not run.evict_task.done():
        run.evict_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await run.evict_task
    agent_runs._RUNS.pop(session_id, None)


def test_replay_buffer_coalesces_document_snapshots_and_obeys_both_caps(monkeypatch):
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 7)
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_BYTES", 520)
    run = agent_runs._Run()

    agent_runs._publish(run, _event("doc_stream_open", title="Draft", language="text"))
    for index in range(200):
        # doc_stream_delta is a full replacement snapshot. Only the latest one
        # should consume replay memory, even though live subscribers see all.
        agent_runs._publish(run, _event("doc_stream_delta", content=f"version-{index}"))
        # Interspersed trace frames exercise whole-event eviction as well as
        # document coalescing.
        agent_runs._publish(
            run,
            _event("agent_step", round=index, detail="trace-" + ("x" * 70)),
        )

    assert len(run.buffer) <= agent_runs.REPLAY_BUFFER_MAX_EVENTS
    assert run.buffer_bytes <= agent_runs.REPLAY_BUFFER_MAX_BYTES
    assert run.buffer_bytes == sum(len(event.encode("utf-8")) for event in run.buffer)
    assert (
        len(run.buffer)
        == len(run.buffer_seqs)
        == len(run.buffer_start_seqs)
        == len(run.buffer_event_types)
        == len(run.buffer_doc_keys)
        == len(run.buffer_protected)
    )
    _assert_no_orphan_document_delta(run)

    doc_snapshots = [
        _payload(event)
        for event in run.buffer
        if isinstance(_payload(event), dict)
        and _payload(event).get("type") == "doc_stream_delta"
    ]
    assert doc_snapshots == [{"type": "doc_stream_delta", "content": "version-199"}]
    assert any(
        _payload(event).get("type") == "doc_stream_open"
        for event in run.buffer
        if isinstance(_payload(event), dict)
    )


def test_replay_keeps_latest_snapshot_for_each_open_document():
    run = agent_runs._Run()
    agent_runs._publish(run, _event("doc_stream_open", title="One"))
    agent_runs._publish(run, _event("doc_stream_delta", content="one-v1"))
    agent_runs._publish(run, _event("doc_stream_delta", content="one-v2"))
    agent_runs._publish(run, _event("doc_stream_open", title="Two"))
    agent_runs._publish(run, _event("doc_stream_delta", content="two-v1"))
    agent_runs._publish(run, _event("doc_stream_delta", content="two-v2"))

    snapshots = [
        _payload(event)["content"]
        for event in run.buffer
        if isinstance(_payload(event), dict)
        and _payload(event).get("type") == "doc_stream_delta"
    ]
    assert snapshots == ["one-v2", "two-v2"]
    _assert_no_orphan_document_delta(run)


def test_document_pair_is_preferred_over_trace_then_evicted_as_a_unit(monkeypatch):
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 2)
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_BYTES", 10_000)
    run = agent_runs._Run()

    agent_runs._publish(run, _event("doc_stream_open", title="Draft"))
    agent_runs._publish(run, _event("doc_stream_delta", content="complete draft"))
    agent_runs._publish(run, _event("tool_progress", tail="disposable trace"))

    assert [
        _payload(event)["type"]
        for event in run.buffer
    ] == ["doc_stream_open", "doc_stream_delta"]
    _assert_no_orphan_document_delta(run)

    # A one-event cap cannot hold the two-frame document state. Both frames
    # must leave together instead of preserving an unusable orphan delta.
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 1)
    agent_runs._trim_buffer(run)
    assert run.buffer == []
    assert run.buffer_bytes == 0


def test_orphan_document_delta_is_live_only_not_replayed():
    run = agent_runs._Run()
    queue = asyncio.Queue(maxsize=4)
    run.subscribers.add(queue)
    orphan = _event("doc_stream_delta", content="no open")

    agent_runs._publish(run, orphan)

    assert run.buffer == []
    _seq, live_event, _start_seq = queue.get_nowait()
    assert live_event == orphan


def test_adjacent_text_deltas_coalesce_for_replay_but_stay_original_live(monkeypatch):
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 1)
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_BYTES", 10_000)
    run = agent_runs._Run()
    queue = asyncio.Queue(maxsize=100)
    run.subscribers.add(queue)
    fragments = [f"word-{index} " for index in range(50)]

    for fragment in fragments:
        agent_runs._publish(run, _delta(fragment))

    assert len(run.buffer) == 1
    assert _payload(run.buffer[0])["delta"] == "".join(fragments)
    live = [queue.get_nowait()[1] for _ in fragments]
    assert [_payload(event)["delta"] for event in live] == fragments
    assert run.buffer_bytes <= agent_runs.REPLAY_BUFFER_MAX_BYTES


def test_text_delta_coalescing_preserves_tool_and_thinking_boundaries():
    run = agent_runs._Run()
    agent_runs._publish(run, _delta("plain-a"))
    agent_runs._publish(run, _delta("plain-b"))
    agent_runs._publish(run, _event("tool_start", name="bash"))
    agent_runs._publish(run, _delta("thought-a", thinking=True))
    agent_runs._publish(run, _delta("thought-b", thinking=True))
    agent_runs._publish(run, _delta("plain-c"))

    payloads = [_payload(event) for event in run.buffer]
    assert payloads == [
        {"delta": "plain-aplain-b"},
        {"type": "tool_start", "name": "bash"},
        {"delta": "thought-athought-b", "thinking": True},
        {"delta": "plain-c"},
    ]


def test_subscriber_text_offset_bookkeeping_is_bounded_and_recent():
    offsets = {}
    for start_seq in range(100):
        agent_runs._remember_text_offset(offsets, start_seq, start_seq + 1, 5)

    assert len(offsets) == 5
    assert list(offsets) == [95, 96, 97, 98, 99]

    # Updating an existing segment makes it recent, so the next insertion
    # removes the genuinely oldest still-relevant segment.
    agent_runs._remember_text_offset(offsets, 95, 500, 5)
    agent_runs._remember_text_offset(offsets, 100, 101, 5)
    assert list(offsets) == [97, 98, 99, 95, 100]
    assert offsets[95] == 500


@pytest.mark.asyncio
async def test_paused_subscriber_gets_only_unseen_coalesced_text_suffix():
    session_id = "bounded-coalesced-text-suffix"
    release_tail = asyncio.Event()

    async def stream():
        yield _delta("prefix-")
        await release_tail.wait()
        yield _delta("middle-")
        yield _delta("suffix")
        yield "data: [DONE]\n\n"

    run = agent_runs.start(session_id, stream())
    try:
        while not run.buffer:
            await asyncio.sleep(0)
        subscriber = agent_runs.subscribe(session_id)
        first = await anext(subscriber)
        assert _payload(first)["delta"] == "prefix-"

        release_tail.set()
        await run.task
        remaining = [event async for event in subscriber]
        text = _payload(first)["delta"] + "".join(
            payload["delta"]
            for payload in map(_payload, remaining)
            if isinstance(payload, dict) and "delta" in payload
        )

        assert text == "prefix-middle-suffix"
        assert _payload(remaining[-1]) == "[DONE]"
    finally:
        await _discard_run(session_id, run)


def test_replay_never_evicts_error_or_terminal_frames(monkeypatch):
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 3)
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_BYTES", 240)
    run = agent_runs._Run()
    persistence_error = (
        "event: error\n"
        f"data: {json.dumps({'code': 'message_persistence_failed', 'status': 500})}\n\n"
    )
    agent_runs._publish(run, persistence_error)
    for index in range(50):
        agent_runs._publish(run, _event("agent_step", round=index, detail="x" * 45))
    agent_runs._publish(run, "data: [DONE]\n\n")

    assert persistence_error in run.buffer
    assert "data: [DONE]\n\n" in run.buffer
    assert len(run.buffer) <= agent_runs.REPLAY_BUFFER_MAX_EVENTS
    assert run.buffer_bytes <= agent_runs.REPLAY_BUFFER_MAX_BYTES


@pytest.mark.asyncio
async def test_stalled_subscriber_is_bounded_and_does_not_block_run(monkeypatch):
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_EVENTS", 12)
    monkeypatch.setattr(agent_runs, "REPLAY_BUFFER_MAX_BYTES", 1_500)
    monkeypatch.setattr(agent_runs, "SUBSCRIBER_QUEUE_MAX_EVENTS", 4)
    session_id = "bounded-stalled-subscriber"
    release_flood = asyncio.Event()

    async def stream():
        yield _event("agent_prep")
        await release_flood.wait()
        for index in range(1_000):
            yield _event("agent_step", round=index, detail="x" * 50)
        yield "data: [DONE]\n\n"

    run = agent_runs.start(session_id, stream())
    try:
        while not run.buffer:
            await asyncio.sleep(0)

        subscriber = agent_runs.subscribe(session_id)
        assert _payload(await anext(subscriber))["type"] == "agent_prep"
        queue = next(iter(run.subscribers))

        # Do not advance the subscriber while the producer emits its flood.
        release_flood.set()
        await asyncio.wait_for(run.task, timeout=1)

        assert run.status == "done"
        assert queue.maxsize == agent_runs.SUBSCRIBER_QUEUE_MAX_EVENTS
        assert queue.qsize() <= agent_runs.SUBSCRIBER_QUEUE_MAX_EVENTS
        assert len(run.buffer) <= agent_runs.REPLAY_BUFFER_MAX_EVENTS
        assert run.buffer_bytes <= agent_runs.REPLAY_BUFFER_MAX_BYTES

        resumed = [event async for event in subscriber]
        resumed_payloads = [_payload(event) for event in resumed]
        assert resumed_payloads[-1] == "[DONE]"
        assert any(
            isinstance(payload, dict)
            and payload.get("type") == "agent_step"
            and payload.get("round") == 999
            for payload in resumed_payloads
        )
    finally:
        await _discard_run(session_id, run)


@pytest.mark.asyncio
async def test_completed_run_replay_is_ordered_and_uses_coalesced_documents():
    session_id = "bounded-reconnect-replay"

    async def stream():
        yield _event("doc_stream_open", title="One")
        yield _event("doc_stream_delta", content="one-v1")
        yield _event("doc_stream_delta", content="one-v2")
        yield _event("doc_stream_open", title="Two")
        yield _event("doc_stream_delta", content="two-v1")
        yield _event("doc_stream_delta", content="two-v2")
        yield "data: [DONE]\n\n"

    run = agent_runs.start(session_id, stream())
    try:
        await run.task
        replay = [event async for event in agent_runs.subscribe(session_id)]
        payloads = [_payload(event) for event in replay]

        assert [
            payload.get("type") if isinstance(payload, dict) else payload
            for payload in payloads
        ] == [
            "doc_stream_open",
            "doc_stream_delta",
            "doc_stream_open",
            "doc_stream_delta",
            "[DONE]",
        ]
        assert [
            payload["content"]
            for payload in payloads
            if isinstance(payload, dict) and payload.get("type") == "doc_stream_delta"
        ] == ["one-v2", "two-v2"]
    finally:
        await _discard_run(session_id, run)
