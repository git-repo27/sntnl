"""Detached agent-run manager.

Keeps an agent/chat stream running server-side after the SSE client disconnects
(tab close, navigate away, refresh). The streaming generator is drained by a
background asyncio task into a per-session replay buffer; SSE clients SUBSCRIBE
to that buffer (replay its bounded, coherent tail, then stream live). Closing
the SSE only drops the subscriber — the drain task keeps going.

The wrapped generator already persists the assistant message to the session on
completion, so reopening the session shows the finished result even if nobody
was connected when it finished. Reconnecting mid-run replays the buffer + streams
live (pick up where it is).

Durability scope: in-memory, survives as long as the server process runs (tab
close / navigation / refresh). It does NOT survive a server restart.
"""
import asyncio
import json
import logging
from typing import Any, AsyncGenerator, Dict, Optional

logger = logging.getLogger(__name__)


class _Run:
    __slots__ = (
        "buffer",
        "buffer_seqs",
        "buffer_start_seqs",
        "buffer_bytes",
        "buffer_event_types",
        "buffer_doc_keys",
        "buffer_protected",
        "subscribers",
        "status",
        "task",
        "evict_task",
        "next_seq",
        "active_doc_key",
        "next_doc_key",
        "active_text_start_seq",
        "active_text_signature",
    )

    def __init__(self) -> None:
        self.buffer: list[str] = []     # ordered, bounded SSE replay log
        self.buffer_seqs: list[int] = []
        self.buffer_start_seqs: list[int] = []
        self.buffer_bytes: int = 0
        self.buffer_event_types: list[Optional[str]] = []
        self.buffer_doc_keys: list[Optional[str]] = []
        self.buffer_protected: list[bool] = []
        self.subscribers: set = set()   # one bounded queue per connected client
        self.status: str = "running"    # running | done | error | stopped
        self.task: Optional[asyncio.Task] = None
        self.evict_task: Optional[asyncio.Task] = None
        self.next_seq: int = 0
        self.active_doc_key: Optional[str] = None
        self.next_doc_key: int = 0
        self.active_text_start_seq: Optional[int] = None
        self.active_text_signature: Optional[dict] = None


_RUNS: Dict[str, _Run] = {}

# Per-run replay caps. Four MiB is enough for a substantial text/tool trace and
# 2,000 events covers normal multi-round runs, while putting a hard bound on a
# detached run that has no reader. Explicit terminal/error events are never
# discarded; in the pathological case where those events alone exceed a cap,
# preserving the failure/completion signal takes precedence over the soft cap.
REPLAY_BUFFER_MAX_EVENTS = 2_000
REPLAY_BUFFER_MAX_BYTES = 4 * 1024 * 1024

# A disconnected/stalled browser must not make the detached producer wait or
# accumulate an unbounded second copy of its stream. On overflow the oldest
# queued item is discarded; subscribe() catches up from the bounded replay log.
SUBSCRIBER_QUEUE_MAX_EVENTS = 256

# How long a FINISHED run (and its bounded replay buffer) is retained after the
# last subscriber disconnects, so a reconnect within the window can still
# replay the result. After this, the run is evicted to bound memory — without
# it, every session that ever streamed kept its entire event log forever.
_EVICT_GRACE_S = 180
_DOC_REPLAY_EVENT_TYPES = frozenset({"doc_stream_open", "doc_stream_delta"})


def _parse_sse(ev: str) -> tuple[str, str, Any]:
    """Return the explicit event name, joined data payload, and decoded JSON."""
    event_name = ""
    data_lines = []
    for line in ev.splitlines():
        if line.startswith("event:"):
            event_name = line[6:].strip().lower()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())

    payload = "\n".join(data_lines)
    data: Any = None
    if payload and payload != "[DONE]":
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            pass
    return event_name, payload, data


def _sse_metadata(run: _Run, ev: str) -> tuple[Optional[str], Optional[str], bool, Any]:
    """Return (event type, document key, protected, JSON) for one SSE frame."""
    event_name, payload, data = _parse_sse(ev)
    if payload == "[DONE]":
        return None, None, True, data

    event_type = data.get("type") if isinstance(data, dict) else None
    normalized_type = str(event_type).lower() if event_type else None
    protected = (
        event_name in {"error", "done"}
        or normalized_type in {"error", "done"}
    )

    doc_key: Optional[str] = None
    if normalized_type in _DOC_REPLAY_EVENT_TYPES:
        explicit_key = None
        if isinstance(data, dict):
            explicit_key = data.get("doc_id") or data.get("document_id")
        if normalized_type == "doc_stream_open":
            run.next_doc_key += 1
            doc_key = (
                f"document:{explicit_key}"
                if explicit_key is not None
                else f"stream:{run.next_doc_key}"
            )
            run.active_doc_key = doc_key
        else:
            if explicit_key is not None:
                doc_key = f"document:{explicit_key}"
                run.active_doc_key = doc_key
            else:
                doc_key = run.active_doc_key
            if doc_key is None:
                # Be defensive about a delta emitted without a preceding open.
                run.next_doc_key += 1
                doc_key = f"stream:{run.next_doc_key}"
                run.active_doc_key = doc_key

    return normalized_type, doc_key, protected, data


def _text_delta_signature(ev: str, data: Any = None) -> Optional[dict]:
    """Metadata shared by adjacent append-style text deltas, or None."""
    event_name, _payload, parsed = _parse_sse(ev)
    if data is None:
        data = parsed
    if (
        event_name
        or not isinstance(data, dict)
        or data.get("type") is not None
        or not isinstance(data.get("delta"), str)
    ):
        return None
    return {key: value for key, value in data.items() if key != "delta"}


def _merge_text_deltas(previous_ev: str, current_ev: str, current_data: Any) -> Optional[str]:
    """Merge compatible adjacent text frames for replay, never live delivery."""
    _event_name, _payload, previous_data = _parse_sse(previous_ev)
    previous_signature = _text_delta_signature(previous_ev, previous_data)
    current_signature = _text_delta_signature(current_ev, current_data)
    if previous_signature is None or previous_signature != current_signature:
        return None
    merged = dict(previous_data)
    merged["delta"] = previous_data["delta"] + current_data["delta"]
    return f"data: {json.dumps(merged)}\n\n"


def _drop_buffer_item(run: _Run, index: int) -> None:
    run.buffer_bytes -= len(run.buffer[index].encode("utf-8"))
    del run.buffer[index]
    del run.buffer_seqs[index]
    del run.buffer_start_seqs[index]
    del run.buffer_event_types[index]
    del run.buffer_doc_keys[index]
    del run.buffer_protected[index]


def _trim_buffer(run: _Run) -> None:
    """Meet both caps without leaving a document snapshot orphaned."""
    while (
        len(run.buffer) > REPLAY_BUFFER_MAX_EVENTS
        or run.buffer_bytes > REPLAY_BUFFER_MAX_BYTES
    ):
        # Document state and coalesced assistant text are useful reconnect
        # state. Shed ordinary trace/tool/progress frames first, oldest first.
        index = next(
            (
                i
                for i, protected in enumerate(run.buffer_protected)
                if not protected
                and run.buffer_event_types[i] not in _DOC_REPLAY_EVENT_TYPES
                and _text_delta_signature(run.buffer[i]) is None
            ),
            None,
        )
        if index is not None:
            _drop_buffer_item(run, index)
            continue

        # If useful replay state itself cannot fit, evict the oldest remaining
        # item. Document state is removed as a unit; a replacement delta without
        # its matching open is not replayable.
        useful_index = next(
            (
                i
                for i, protected in enumerate(run.buffer_protected)
                if not protected
            ),
            None,
        )
        if useful_index is not None:
            if run.buffer_event_types[useful_index] not in _DOC_REPLAY_EVENT_TYPES:
                _drop_buffer_item(run, useful_index)
                continue
            doc_key = run.buffer_doc_keys[useful_index]
            matching = [
                i
                for i, candidate_key in enumerate(run.buffer_doc_keys)
                if candidate_key == doc_key
                and run.buffer_event_types[i] in _DOC_REPLAY_EVENT_TYPES
            ]
            for matching_index in reversed(matching or [useful_index]):
                _drop_buffer_item(run, matching_index)
            continue

        # Error and terminal frames are the minimum coherent replay tail.
        break


def _queue_put_drop_oldest(
    q: asyncio.Queue,
    item: tuple[Optional[int], Optional[str], Optional[int]],
) -> None:
    """Non-blocking bounded queue put, retaining the newest live events."""
    try:
        q.put_nowait(item)
        return
    except asyncio.QueueFull:
        pass
    try:
        q.get_nowait()
    except asyncio.QueueEmpty:
        pass
    try:
        q.put_nowait(item)
    except asyncio.QueueFull:
        # Another callback cannot normally interleave with the synchronous
        # get/put pair, but failure here must never block the producer.
        pass


def _remember_text_offset(
    offsets: Dict[int, int],
    start_seq: int,
    value: int,
    max_segments: int,
) -> None:
    """Record a recent text segment without growing subscriber state forever."""
    # Reinsert updates at the end so the ordinary insertion-ordered dict acts
    # as a tiny LRU. Replay entries plus queued events bound the starts a
    # subscriber can still encounter, so older offsets are no longer useful.
    offsets.pop(start_seq, None)
    offsets[start_seq] = value
    while len(offsets) > max_segments:
        del offsets[next(iter(offsets))]


def _publish(run: _Run, ev: str) -> None:
    """Append one SSE event and fan it out to every live subscriber."""
    live_ev = ev
    seq = run.next_seq
    run.next_seq += 1
    event_type, doc_key, protected, data = _sse_metadata(run, ev)
    entry_start_seq = seq

    # Adjacent ordinary text deltas are append-style. Merge them only in the
    # replay copy so a reconnect retains the full plain-text prefix without
    # spending one event slot per token. Exact non-delta metadata equality
    # keeps reasoning boundaries intact, and any tool/event frame resets the
    # segment so ordering around agent actions cannot collapse.
    text_signature = _text_delta_signature(ev, data)
    if text_signature is not None:
        if (
            run.active_text_signature == text_signature
            and run.active_text_start_seq is not None
            and run.buffer
            and run.buffer_start_seqs[-1] == run.active_text_start_seq
        ):
            merged_ev = _merge_text_deltas(run.buffer[-1], ev, data)
        else:
            merged_ev = None
        if merged_ev is not None:
            entry_start_seq = run.active_text_start_seq
            _drop_buffer_item(run, len(run.buffer) - 1)
            ev = merged_ev
        else:
            run.active_text_start_seq = seq
            entry_start_seq = seq
        run.active_text_signature = text_signature
    else:
        run.active_text_start_seq = None
        run.active_text_signature = None

    # doc_stream_delta carries the complete content generated so far, not an
    # append-only fragment. Keep the newest replacement per document for
    # reconnect instead of retaining every progressively larger copy.
    if event_type == "doc_stream_delta" and doc_key is not None:
        for index in range(len(run.buffer) - 1, -1, -1):
            if (
                run.buffer_event_types[index] == "doc_stream_delta"
                and run.buffer_doc_keys[index] == doc_key
            ):
                _drop_buffer_item(run, index)
                break

    # A delta whose open was already evicted (or was never emitted) is useful
    # live but cannot be applied coherently during replay.
    should_buffer = not (
        event_type == "doc_stream_delta"
        and not any(
            buffered_type == "doc_stream_open" and buffered_key == doc_key
            for buffered_type, buffered_key in zip(
                run.buffer_event_types,
                run.buffer_doc_keys,
            )
        )
    )

    if should_buffer:
        run.buffer.append(ev)
        run.buffer_seqs.append(seq)
        run.buffer_start_seqs.append(entry_start_seq)
        run.buffer_bytes += len(ev.encode("utf-8"))
        run.buffer_event_types.append(event_type)
        run.buffer_doc_keys.append(doc_key)
        run.buffer_protected.append(protected)
        _trim_buffer(run)

    for q in list(run.subscribers):
        try:
            _queue_put_drop_oldest(q, (seq, live_ev, entry_start_seq))
        except Exception:
            pass


def _schedule_evict(session_id: str) -> None:
    """(Re)arm a grace-period eviction for a terminal run with no subscribers.
    Identity-checked so a run that gets replaced/reused is never evicted by a
    stale timer."""
    run = _RUNS.get(session_id)
    if run is None:
        return
    if run.evict_task and not run.evict_task.done():
        run.evict_task.cancel()

    async def _evict(run_ref: _Run) -> None:
        try:
            await asyncio.sleep(_EVICT_GRACE_S)
        except asyncio.CancelledError:
            return
        cur = _RUNS.get(session_id)
        if cur is run_ref and cur.status != "running" and not cur.subscribers:
            _RUNS.pop(session_id, None)

    run.evict_task = asyncio.create_task(_evict(run))


def is_active(session_id: str) -> bool:
    r = _RUNS.get(session_id)
    return bool(r and r.status == "running")


def get_status(session_id: str) -> Optional[str]:
    r = _RUNS.get(session_id)
    return r.status if r else None


async def _drain(session_id: str, agen: AsyncGenerator[str, None],
                 prev_task: Optional[asyncio.Task] = None) -> None:
    """Pull every event from the wrapped generator into the run buffer, fanning
    each out to live subscribers. Runs to completion regardless of subscribers."""
    run = _RUNS.get(session_id)
    if run is None:
        return
    # If this run replaced an in-flight one (rapid double-send), wait for that
    # one to fully finish first. Its CancelledError handler calls aclose(), which
    # persists its partial response — letting it complete before we start writing
    # keeps the two runs' session saves sequential instead of interleaved.
    if prev_task is not None and not prev_task.done():
        try:
            await asyncio.wait({prev_task})
        except asyncio.CancelledError:
            raise            # our own cancellation — propagate
        except Exception:
            pass
    try:
        async for ev in agen:
            _publish(run, ev)
        if run.status == "running":
            run.status = "done"
    except asyncio.CancelledError:
        run.status = "stopped"
        # Let the wrapped generator's own CancelledError handler run (it saves
        # the partial response to the session).
        try:
            await agen.aclose()
        except Exception:
            pass
    except Exception as e:
        logger.error("[agent-run] %s failed: %s", session_id, e, exc_info=True)
        run.status = "error"
        _publish(
            run,
            "event: error\n"
            f"data: {json.dumps({'error': 'Agent run failed before completion.', 'status': 500})}\n\n",
        )
        _publish(run, "data: [DONE]\n\n")
    finally:
        # Wake every subscriber with the end sentinel so their SSE closes.
        for q in list(run.subscribers):
            try:
                _queue_put_drop_oldest(q, (None, None, None))
            except Exception:
                pass
        # Run is terminal — arm the grace timer so it (and its buffer) is
        # eventually freed even if nobody ever reconnects. subscribe() cancels
        # this on connect and re-arms on disconnect.
        _schedule_evict(session_id)


def start(session_id: str, agen: AsyncGenerator[str, None]) -> _Run:
    """Start a detached run draining `agen` for a session. If a run is already in
    flight for this session (e.g. a rapid double-send), it's cancelled first."""
    prev = _RUNS.get(session_id)
    prev_task: Optional[asyncio.Task] = None
    if prev:
        if prev.task and not prev.task.done():
            prev.task.cancel()
            prev_task = prev.task   # new run awaits this before it starts writing
        if prev.evict_task and not prev.evict_task.done():
            prev.evict_task.cancel()
    run = _Run()
    _RUNS[session_id] = run
    run.task = asyncio.create_task(_drain(session_id, agen, prev_task))
    return run


async def subscribe(session_id: str) -> AsyncGenerator[str, None]:
    """Replay the run's buffer from the start, then stream live until it ends.
    Safe to call repeatedly (reconnect) and from multiple clients at once."""
    run = _RUNS.get(session_id)
    if run is None:
        return
    q: asyncio.Queue = asyncio.Queue(maxsize=max(1, SUBSCRIBER_QUEUE_MAX_EVENTS))
    run.subscribers.add(q)            # register BEFORE replaying so nothing is missed
    # A live subscriber is connected — don't let a pending grace timer evict
    # the run out from under it mid-replay.
    if run.evict_task and not run.evict_task.done():
        run.evict_task.cancel()
    try:
        last_seq = -1
        text_offsets: Dict[int, int] = {}
        text_offset_max_segments = max(
            1,
            REPLAY_BUFFER_MAX_EVENTS + q.maxsize,
        )

        def replay_frame(ev: str, start_seq: int) -> Optional[str]:
            """Return only the unseen suffix of a coalesced text segment."""
            _event_name, _payload, data = _parse_sse(ev)
            if _text_delta_signature(ev, data) is None:
                return ev
            content = data["delta"]
            consumed = text_offsets.get(start_seq, 0)
            _remember_text_offset(
                text_offsets,
                start_seq,
                max(consumed, len(content)),
                text_offset_max_segments,
            )
            if consumed >= len(content):
                return None
            if consumed == 0:
                return ev
            suffix = dict(data)
            suffix["delta"] = content[consumed:]
            return f"data: {json.dumps(suffix)}\n\n"

        def track_live_frame(ev: str, start_seq: int) -> None:
            """Track original live fragments against their replay segment."""
            _event_name, _payload, data = _parse_sse(ev)
            if _text_delta_signature(ev, data) is not None:
                _remember_text_offset(
                    text_offsets,
                    start_seq,
                    text_offsets.get(start_seq, 0) + len(data["delta"]),
                    text_offset_max_segments,
                )

        # Snapshot after registration. Events published after this point enter
        # the live queue; if that queue overflows while the client consumes the
        # snapshot, the current bounded buffer provides a catch-up tail.
        for seq, start_seq, ev in list(
            zip(run.buffer_seqs, run.buffer_start_seqs, run.buffer)
        ):
            replay_ev = replay_frame(ev, start_seq)
            if replay_ev is not None:
                yield replay_ev
            last_seq = max(last_seq, seq)
        # The producer can advance (or finish) while the subscriber is paused
        # at any replay yield. Catch up until the buffer is stable before
        # deciding whether to enter the live-queue phase.
        while True:
            tail = [
                (seq, start_seq, ev)
                for seq, start_seq, ev in zip(
                    run.buffer_seqs,
                    run.buffer_start_seqs,
                    run.buffer,
                )
                if seq > last_seq
            ]
            if tail:
                for seq, start_seq, ev in tail:
                    replay_ev = replay_frame(ev, start_seq)
                    if replay_ev is not None:
                        yield replay_ev
                    last_seq = seq
                continue
            if run.status != "running":
                return
            break
        heartbeat_idx = 0
        while True:
            try:
                seq, ev, start_seq = await asyncio.wait_for(q.get(), timeout=10.0)
            except asyncio.TimeoutError:
                # Keep slow local models/proxies alive while they prefill before
                # the first token. SSE comments are ignored by the UI but reset
                # browser/proxy idle timers, which prevents "empty response"
                # disconnects on llama.cpp first-token latencies of 30s+.
                if run.status == "running":
                    heartbeat_idx += 1
                    yield f": heartbeat {heartbeat_idx}\n\n"
                    continue
                seq, ev, start_seq = (None, None, None)
            if seq is not None and seq == last_seq + 1:
                # The common live-stream path is contiguous and needs no
                # replay-log scan. Gaps mean this bounded queue dropped one or
                # more old items while its subscriber was stalled.
                track_live_frame(ev, start_seq)
                yield ev
                last_seq = seq
                continue
            # Prefer the replay log's ordered catch-up tail. It may have
            # coalesced document snapshots or evicted older non-essential
            # frames while this subscriber was stalled.
            caught_up = False
            for buffered_seq, buffered_start_seq, buffered_ev in list(
                zip(run.buffer_seqs, run.buffer_start_seqs, run.buffer)
            ):
                if buffered_seq > last_seq:
                    replay_ev = replay_frame(buffered_ev, buffered_start_seq)
                    if replay_ev is not None:
                        yield replay_ev
                    last_seq = buffered_seq
                    if buffered_seq == seq:
                        caught_up = True
            if seq is None:            # end sentinel
                break
            if seq > last_seq and not caught_up:
                # The queued live frame was evicted from replay before we read
                # it. It is still useful if no newer buffered frame superseded
                # it, and yielding it does not grow retained memory.
                track_live_frame(ev, start_seq)
                yield ev
                last_seq = seq
    finally:
        run.subscribers.discard(q)
        # Last subscriber gone on a finished run — (re)arm eviction so the
        # buffer doesn't linger indefinitely.
        if not run.subscribers and run.status != "running":
            _schedule_evict(session_id)


def stop(session_id: str) -> bool:
    """Cancel an in-flight run (the wrapped generator saves its partial)."""
    run = _RUNS.get(session_id)
    if run and run.task and not run.task.done():
        run.task.cancel()
        return True
    return False
