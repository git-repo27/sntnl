# Deep code review — 2026-07-13

## Summary

This review found **0 P0, 18 P1, 14 P2, and 1 P3 findings**. No unconfirmed items are included. The strongest findings were proved from the full code path; the two SQLite migration failures were also checked against SQLite behavior, and 269 focused tests passed without invalidating the findings.

The five most important findings in plain language are:

1. “Incognito” chats are written to the database, yet a separate cleanup path can delete an incognito chat that is still in use after ten minutes.
2. A legacy scheduled-task upgrade can erase all task-run history, leave a broken database reference, and rebuild the task table without columns the application still expects.
3. Pressing Stop during an agent tool call stops the chat stream but can leave the actual tool action running in the background.
4. Routine API-token checks, speech work, system monitoring, and briefing fetches run blocking work on the shared async server thread, so one slow operation can freeze unrelated requests.
5. The shared HUD/classic voice controls advertise browser speech providers as ready even though their server endpoints cannot use those providers; the remote partial-transcription loop also serially reprocesses the growing recording and misses the four-second final deadline.

Coverage was deepest on the requested high-blast-radius seams: agent loop/tool execution/chat streaming, core authentication/database/session infrastructure, route-to-JavaScript contracts, shell and monitoring, briefing/STT/TTS/market/terminal services, and `chatStream.js`, `tileManager.js`, `modalManager.js`, `voiceCore.js`, and `sw.js`. The remaining route tail and lower-priority RAG, memory, research, YouTube, companion, TUI, and MCP internals were sampled rather than reviewed line by line; no claims are made that those areas are exhaustive.

## Findings

### P1-01 — The scheduled-task upgrade can erase run history and leave the task schema unusable

- **Location:** `core/database.py:70-75`, `core/database.py:605-607`, `core/database.py:651-667`, `core/database.py:1426-1474`
- **Defect:** The legacy task migration renames and drops the parent table while foreign keys are enabled, then recreates only part of the current task schema.
- **Failure scenario:** Start with the older `scheduled_tasks` schema where `prompt`, `schedule`, or `scheduled_time` is `NOT NULL` and at least one `task_runs` row exists, then start the upgraded app. SQLite retargets the child foreign key to `_old_scheduled_tasks`; dropping that table cascades away the run rows and leaves `task_runs.task_id` pointing at the removed table. The replacement also lacks mapped columns including `character_id`, `max_steps`, and `email_results`, so later ORM reads/inserts can fail. An in-memory SQLite reproduction during this review deleted the child row and left `PRAGMA foreign_key_list(task_runs)` naming `_old_scheduled_tasks`.
- **Minimal fix direction:** Replace this with one transactional, full-schema migration that copies every current column and index and explicitly rebuilds child foreign keys; add a legacy-schema upgrade fixture containing task history.

### P1-02 — A model-endpoint upgrade deliberately deletes every configured endpoint

- **Location:** `core/database.py:802-816`, `core/database.py:1815-1822`
- **Defect:** If an old `model_endpoints` table has `url` but not `base_url`, startup drops the entire table instead of migrating its rows.
- **Failure scenario:** Upgrade an installation that still has the old column name. `_migrate_model_endpoints()` drops the table before `create_all()` recreates it, so all endpoint URLs, provider keys, enabled flags, and names disappear and chats have no configured model target after restart.
- **Minimal fix direction:** Transactionally copy the old rows into the current schema while mapping `url` to `base_url`, preserving all other data, and test an upgrade populated with multiple endpoints.

### P1-03 — A damaged authentication file reopens public first-run admin setup

- **Location:** `core/auth.py:121-141`, `core/auth.py:246-267`, `app.py:225-237`, `app.py:367-371`, `routes/auth_routes.py:98-114`
- **Defect:** An existing but unreadable or malformed `auth.json` is treated exactly like a never-configured installation.
- **Failure scenario:** Truncate or corrupt `auth.json`, then restart. Loading catches the error and sets `_config = {}`; `/api/auth/setup` is publicly exempt and now accepts a new initial admin. If the directory remains writable, the attacker’s setup overwrites what could otherwise have been recovered.
- **Minimal fix direction:** Distinguish “file missing” from “file corrupt/unreadable,” fail closed into an explicit local recovery state, and never expose first-run setup for an existing damaged credential store.

### P1-04 — Incognito chats are persisted and can then be deleted while still active

- **Location:** `core/models.py:94-107`, `core/session_manager.py:220-269`, `routes/chat_helpers.py:429-435`, `routes/chat_helpers.py:1024-1092`, `routes/session_routes.py:213-248`, `static/js/sessions.js:269-279`, `static/js/sessions.js:1632-1645`, `static/js/sessions.js:1941-1945`
- **Defect:** Incognito uses ordinary persistent sessions/messages, while a name-and-age cleanup later treats every such session as abandoned without checking its owner or activity.
- **Failure scenario:** Send a normal incognito turn: both user and assistant calls go through `Session.add_message()` and are committed to `chat_messages`, contrary to the frontend’s “doesn’t persist” assumption. Keep that chat open for more than ten minutes and trigger `/api/sessions`—even from another user—and the route deletes every old `Nobody`/`Incognito` row based on creation time, including the live chat and its messages.
- **Minimal fix direction:** Add a real transient-session flag and an in-memory-only append path; purge only owner-scoped, inactive transient sessions after an activity lease while excluding active agent runs, and scrub legacy transient rows.

### P1-05 — Chats beyond a global 100-session startup limit disappear from the sidebar

- **Location:** `core/session_manager.py:81-100`, `core/session_manager.py:623-630`, `routes/session_routes.py:249-315`
- **Defect:** The session sidebar is built from a global in-memory cache that loads only the newest 100 nonempty chats at startup.
- **Failure scenario:** Create 101 active chats and restart: the oldest chat remains in SQLite but is absent from `/api/sessions`. In a multi-user installation, one prolific user’s newest 100 chats can consume the whole cache and make another user’s entire sidebar empty; the route’s database query only builds metadata maps and never adds the missing sessions.
- **Minimal fix direction:** List sessions directly from an owner-scoped, paginated database query and use the cache only to hydrate a selected chat’s history.

### P1-06 — Stop can leave the agent’s current tool action running

- **Location:** `src/agent_loop.py:3605-3634`, `src/agent_runs.py:207-212`, `routes/chat_routes.py:1460-1468`
- **Defect:** The agent loop creates an independent task for each tool but has no cancellation cleanup that cancels and awaits that child task.
- **Failure scenario:** Start a slow or state-changing tool, wait for `tool_start`, then press Stop. The route cancels the outer run while it is waiting on the progress queue; asyncio does not automatically cancel the separately created `_tool_task`, so the shell/API/document action can finish after the UI says the run stopped, with its result discarded.
- **Minimal fix direction:** Own the child task in a `try/finally`, cancel and await it on cancellation, and require each effectful tool implementation to propagate cancellation and clean up its resources.

### P1-07 — Every successful AI UI action is applied twice

- **Location:** `src/agent_loop.py:3713-3717`, `src/agent_loop.py:3792-3823`, `static/js/chat.js:2554-2556`, `static/js/chat.js:2602-2604`, `static/js/chatStream.js:186-205`
- **Defect:** The backend transports the same `ui_control` result once as a standalone event and again inside `tool_output`, and the browser executes both copies.
- **Failure scenario:** Ask the agent to draft an email reply. Both events start `openReplyDraft()` without awaiting each other; each flow can observe no existing draft and POST a new `/api/document`, producing duplicate reads, duplicate draft documents, or modal churn. Opening the email panel deterministically runs its rebuild/open path twice.
- **Minimal fix direction:** Choose one canonical live event, or attach a stable tool-call/event ID and deduplicate before applying it in the browser.

### P1-08 — Several AI “open/toggle the interface” commands report success but do nothing or open the wrong place

- **Location:** `src/ai_interaction.py:570-615`, `src/ai_interaction.py:775-818`, `static/js/chatStream.js:21-45`, `static/js/chatStream.js:146-184`, `static/js/sessions.js:2987-2994`, `static/index.html:259`, `static/index.html:703`, `static/index.html:841`, `static/index.html:953`
- **Defect:** The server’s UI command names have drifted from the current frontend controls and exported panel APIs.
- **Failure scenario:** “Open settings” and “open skills” look for nonexistent `open-settings-btn` and `skills-btn` elements, so nothing happens; “open chats/history” calls `openLibrary()` without a tab and opens Documents; “toggle documents off” stores a `document_editor` value that no frontend behavior consumes. The tool still returns a success message in every case.
- **Minimal fix direction:** Route all AI UI actions through the same tested functions used by real clicks, remove unsupported commands, and make panel/tab names a shared contract rather than DOM-ID guesses.

### P1-09 — Browser speech providers are advertised to controls that can only call server speech

- **Location:** `services/stt/stt_service.py:60-73`, `services/stt/stt_service.py:282-291`, `routes/stt_routes.py:93-114`, `services/tts/tts_service.py:109-124`, `services/tts/tts_service.py:224-234`, `routes/tts_routes.py:32-68`, `static/shared/voiceCore.js:804-841`, `static/shared/voiceCore.js:967-988`, `static/sntnl/js/voice.js:72-110`
- **Defect:** STT/TTS stats say browser mode is available, but the shared HUD/classic clients interpret that as server-endpoint availability even though both server services return no result for browser mode.
- **Failure scenario:** Select Browser STT: HUD/classic voice says READY, records, POSTs `/api/stt/transcribe`, and receives 500 because `transcribe()` returns `None`. Select Browser TTS: HUD sees `available: true`, POSTs `/api/tts/synthesize`, receives 500, and silently plays no acknowledgement. The separate chat microphone and classic TTS manager do contain browser-specific implementations, which confirms this is client-path drift.
- **Minimal fix direction:** Publish separate browser-capable and server-capable flags; either implement Web Speech in the shared core/HUD or mark that path unavailable, and reject browser mode at server-only routes with a clear 503.

### P1-10 — The remote voice partial loop re-transcribes the growing recording serially and delays the final past the client watchdog

- **Location:** `deploy/stt-4070/server.py:76-107`, `deploy/stt-4070/server.py:151-159`, `deploy/stt-4070/server.py:163-214`, `static/shared/voiceCore.js:19`, `static/shared/voiceCore.js:804-824`
- **Defect:** Synchronous Whisper inference runs directly inside the remote async WebSocket receive loop for every 15 KB partial threshold and again for the final result.
- **Failure scenario:** During a longer utterance, the first partial blocks receipt of later audio and the `end` frame. Once it finishes, queued chunks must be consumed in order and repeatedly trigger full inference over an ever-growing buffer before the final frame can be read; total work grows roughly quadratically. The client waits only four seconds after release, marks streaming failed, and falls back to buffered POST even though the socket itself is healthy. This is a code root cause for streaming-partials failure and is independent of the known environmental WebSocket-upgrade black hole.
- **Minimal fix direction:** Move inference off the event loop, coalesce or cancel stale partial jobs, give the final job priority, and avoid reprocessing the entire recording for every partial.

### P1-11 — Normal operations can freeze the shared async server thread

- **Location:** `app.py:373-395`, `routes/stt_routes.py:83-144`, `routes/tts_routes.py:22-68`, `services/monitoring/collector.py:109-279`, `services/monitoring/system_metrics.py:169-186`, `services/briefing/runner.py:128-143`, `services/briefing/fetcher.py:54-61`, `services/briefing/extractor.py:32-62`
- **Defect:** Multiple async request/background paths directly perform synchronous password hashing, HTTP calls, model inference, subprocess execution, filesystem/database work, and feed extraction.
- **Failure scenario:** A bearer-token check took about 226 ms locally and runs for every token request; a configured speech endpoint can block for up to 60 seconds; `nvidia-smi` can block a monitoring poll for three seconds; and each briefing feed/article can block for 15 seconds. While any of those calls is running, unrelated chat, health, monitoring, and WebSocket work on that worker cannot advance, and the async request timeout cannot fire while the loop itself is blocked.
- **Minimal fix direction:** Offload bounded synchronous operations with `asyncio.to_thread()` or use real async clients, serialize model initialization, and give every external call an explicit timeout/cancellation path.

### P1-12 — Shell commands and their descendants can survive timeout or client cancellation

- **Location:** `routes/shell_routes.py:424-451`, `routes/shell_routes.py:471-503`, `routes/shell_routes.py:564-577`, `routes/shell_routes.py:866-955`
- **Defect:** Pipe and PTY streaming cleanup kills only the immediate process on selected paths, and cancellation can bypass process termination entirely.
- **Failure scenario:** Start a long-running pipe stream and close/abort it: Starlette cancels the generator, `CancelledError` bypasses `except Exception`, and `finally` cancels only reader tasks, leaving the child alive. On timeout, a shell command that spawned descendants kills only the shell; the PTY path even creates a new process group with `setsid` but still calls only `proc.kill()`, so grandchildren can remain running.
- **Minimal fix direction:** Start every non-detached command in a dedicated process group, terminate then kill the whole group in timeout/disconnect/cancellation `finally`, and always await process reaping before returning.

### P1-13 — Limited API tokens can invoke unrestricted speech work and clear the global TTS cache

- **Location:** `app.py:415-421`, `src/auth_helpers.py:55-69`, `routes/stt_routes.py:83-126`, `routes/tts_routes.py:22-87`
- **Defect:** Speech stats enforce a scope, but STT transcription/VAD and TTS synthesis/cache clearing have no route-level user or scope check.
- **Failure scenario:** Present any valid `ody_` token, including one minted only for chat or with no speech-related scope. Global middleware accepts it, and these handlers run expensive local/remote inference; the same token can also clear the cache shared by all users.
- **Minimal fix direction:** Add an explicit speech scope or deny bearer tokens on these browser-only routes, and require admin authority for global cache maintenance.

### P1-14 — Briefing URL checks can be bypassed by DNS or redirects to internal services

- **Location:** `services/briefing/security.py:49-102`, `services/briefing/fetcher.py:54-61`, `services/briefing/fetcher.py:160-186`, `services/briefing/extractor.py:32-62`
- **Defect:** URL validation checks only literal host text before the request and does not validate DNS results or each automatically followed redirect.
- **Failure scenario:** A configured public HTTPS feed returns a redirect to `http://127.0.0.1:7000/...`, or a feed article points through an attacker-controlled public hostname that resolves to a private address. The initial string passes validation and `urllib.request.urlopen()` follows/resolves it, allowing the briefing worker to read internal HTTP endpoints.
- **Minimal fix direction:** Resolve and reject every non-public A/AAAA address, disable automatic redirects or validate every hop, and defend against DNS rebinding by connecting to a pinned validated address while preserving the Host/TLS name.

### P1-15 — Shared CalDAV events can break another user’s calendar sync

- **Location:** `core/database.py:1680-1685`, `src/caldav_sync.py:166-176`, `src/caldav_sync.py:436-455`, `src/caldav_sync.py:483-486`
- **Defect:** A VEVENT UID is the global primary key even though the same event UID legitimately appears in multiple calendars/accounts.
- **Failure scenario:** Two users subscribe to the same/shared event. The first sync inserts its UID; the second calendar’s scoped lookup correctly refuses to steal that row, but its insert collides with the global primary key and the per-calendar exception handler rolls back that calendar’s sync.
- **Minimal fix direction:** Use a surrogate row ID with uniqueness on `(calendar_id, uid)` and scope tombstones and all related lookups the same way.

### P1-16 — Concurrent logins can return valid cookies that are missing after restart

- **Location:** `core/auth.py:159-166`, `core/auth.py:588-603`, `core/atomic_io.py:21-33`
- **Defect:** Session mutation and persistence are not one locked operation, and every same-process writer uses the same PID-named temporary file.
- **Failure scenario:** Two users log in concurrently. Their threads can take different snapshots, truncate/write the same temp path, or replace that path before the other writer does; save errors are swallowed, both cookies are returned, but `sessions.json` may contain only one session or a stale snapshot, logging the other user out on restart.
- **Minimal fix direction:** Serialize mutation, snapshot, write, and replace for each destination and give every write a unique same-directory temporary filename.

### P1-17 — Chat message persistence failures are hidden from the user

- **Location:** `core/models.py:94-107`, `core/session_manager.py:213-276`, `routes/chat_helpers.py:1024-1085`
- **Defect:** The in-memory transcript is updated first, while SQLite errors are logged and rolled back without being returned or raised to the streaming caller.
- **Failure scenario:** A database lock, full disk, or I/O error occurs while saving the user or assistant message. The UI still renders a successful turn from memory and the stream completes normally, but a restart silently loses that message because no database row was committed.
- **Minimal fix direction:** Return/propagate persistence failure with a bounded retry, acknowledge the message only after commit, and reconcile or mark the in-memory entry as unsaved if persistence cannot complete.

### P1-18 — Large terminal input can be silently truncated or close the session

- **Location:** `services/terminal/__init__.py:168-209`, `routes/sntnl_hud_routes.py:578-589`
- **Defect:** The nonblocking PTY writer calls `os.write()` once and ignores how many bytes were actually written.
- **Failure scenario:** Paste a large command or block of text into the HUD terminal while the PTY buffer is pressured. A legal partial write discards the unwritten tail; `EAGAIN` is treated as a fatal `OSError` and closes the entire terminal session.
- **Minimal fix direction:** Serialize a write-all loop that handles partial writes and waits for writability on `EAGAIN`, with a bounded input queue and frame-size cap.

### P2-01 — The chat proxy silently drops agent events that the browser implements

- **Location:** `src/agent_loop.py:2876`, `src/agent_loop.py:3572-3575`, `src/agent_loop.py:3600-3633`, `routes/chat_routes.py:1308-1355`, `static/js/chat.js:1674-1684`, `static/js/chat.js:2425-2445`, `static/js/chat.js:2666-2674`
- **Defect:** `agent_prep`, `tool_progress`, and `budget_exceeded` are omitted from the route’s event whitelist and never reach the frontend.
- **Failure scenario:** Run a long shell tool: the agent emits elapsed/tail events and the browser has a renderer, but the route discards them. Configure a tool-call budget and hit it: the agent stops, yet the browser’s “Tool budget reached” branch never runs, leaving an unexplained end after the last tool.
- **Minimal fix direction:** Forward the complete typed event protocol transparently or define one shared allowlist/schema used by producer, proxy, and consumer tests.

### P2-02 — Two different handlers claim the same compact-session endpoint

- **Location:** `routes/session_routes.py:916-994`, `routes/history/history_routes.py:633-766`, `app.py:617-620`, `app.py:647-649`, `static/js/slashCommands.js:2058-2067`
- **Defect:** Two independently implemented POST handlers register `/api/session/{session_id}/compact` with incompatible behavior and response shapes.
- **Failure scenario:** Registration order makes the session-router version win in production, while history-router tests can pass against an unreachable implementation. A developer fixes timeout, tail size, tool-call persistence, or errors in the second handler and sees green tests, but live users receive the unchanged first behavior.
- **Minimal fix direction:** Keep one handler/service and test it through the fully assembled application router.

### P2-03 — Shell output limits are applied after memory has already grown without limit

- **Location:** `routes/shell_routes.py:424-437`, `routes/shell_routes.py:877-904`, `routes/shell_routes.py:923-955`, `routes/shell_routes.py:645-700`
- **Defect:** Non-streaming execution buffers all output before slicing, streaming uses an unbounded queue and unbounded no-newline buffer, and tmux polling repeatedly reads the whole growing log.
- **Failure scenario:** Run a verbose command or one that emits a huge line. The process can exhaust server memory despite `MAX_OUTPUT`; a slow SSE client lets the queue grow indefinitely, and the tmux path becomes increasingly expensive as it rereads all prior output each poll.
- **Minimal fix direction:** Enforce byte caps while draining, use bounded queues/backpressure, split oversized lines, and tail logs incrementally by offset.

### P2-04 — A dead second shell implementation has already drifted from the live routes

- **Location:** `services/shell/service.py:34-163`, `services/__init__.py:15-35`, `routes/shell_routes.py:807-956`, `app.py:733-735`
- **Defect:** `ShellService` is exported and tested but has no production caller; the app uses a separate route-local implementation with overlapping cleanup and buffering bugs.
- **Failure scenario:** A maintainer fixes or tests `services/shell/service.py` and reasonably believes shell execution is corrected, but production still runs the duplicated code in `routes/shell_routes.py`.
- **Minimal fix direction:** Consolidate execution/streaming in one service and make routes and tests call that implementation.

### P2-05 — The market watchlist is shared across all users

- **Location:** `routes/market_routes.py:112-133`, `services/market/watchlist.py:14-15`, `services/market/watchlist.py:73-90`
- **Defect:** Authenticated watchlist routes ignore the current user and read/write one global `data/watchlist.json`.
- **Failure scenario:** User A edits their watchlist; User B immediately sees A’s symbols and can overwrite them, even though the rest of the app presents the feature as each signed-in user’s state.
- **Minimal fix direction:** Store the watchlist by owner in the database or an owner-keyed file and migrate the existing global list as a legacy default.

### P2-06 — Market cache entries and per-key locks are never removed

- **Location:** `services/market/providers.py:61-70`, `services/market/providers.py:289-311`, `routes/market_routes.py:150-177`
- **Defect:** TTL controls reuse but not eviction, and each new symbol/range/interval permanently allocates a cache key and lock—even when fetching fails.
- **Failure scenario:** An authenticated client requests many valid-looking symbols or unique range/interval combinations. `_FETCH_LOCKS.setdefault()` grows on every key before provider validation and neither dictionary is pruned, so process memory grows for the life of the service.
- **Minimal fix direction:** Use a capped TTL/LRU cache, remove expired entries, and delete unused per-key locks after each single-flight operation.

### P2-07 — TTS caching grows without limit and can replay audio from old settings

- **Location:** `services/tts/tts_service.py:128-148`, `services/tts/tts_service.py:239-261`, `static/js/tts-ai.js:14`, `static/js/tts-ai.js:95-103`, `static/js/tts-ai.js:122-153`, `static/js/tts-ai.js:447-452`
- **Defect:** The server never evicts generated files, while the browser keeps unlimited blob URLs keyed only by a small text hash rather than provider/voice/speed.
- **Failure scenario:** Long-running use with unique messages steadily fills disk and browser memory. Change the configured voice and replay the same sentence in the same page: the text-only client key can return audio generated with the previous voice; hash collisions can also return unrelated audio.
- **Minimal fix direction:** Add capped LRU/TTL eviction on both sides, revoke evicted blob URLs, and include provider/model/voice/speed plus a collision-resistant text digest in the key.

### P2-08 — The service worker cannot provide the offline root page it was written to cache

- **Location:** `static/index.html:2734`, `static/sw.js:15-18`, `static/sw.js:91-126`, `static/sw.js:130-140`
- **Defect:** Registering `/static/sw.js` with default scope limits it to `/static/`, so it cannot intercept `/`, and background cache writes are not tied to the fetch event lifetime.
- **Failure scenario:** Install the PWA, go offline, and navigate to `/`: the worker’s root navigation branch is outside its scope and never runs. For controlled static requests, the response may finish and the worker may be suspended before its unreturned `cache.put()` promise completes, leaving stale/missing cache entries.
- **Minimal fix direction:** Serve/register the worker at root or explicitly permit scope `/` with `Service-Worker-Allowed`, then return/await cache writes or attach them with `event.waitUntil()`.

### P2-09 — Closing dynamic modals skips the metadata cleanup provided by `unregister()`

- **Location:** `static/js/modalManager.js:1141-1219`, `static/js/modalManager.js:1306-1349`, `static/js/emailLibrary.js:5673-5746`
- **Defect:** `close()` deletes basic state directly instead of calling `unregister()`, leaving custom labels, custom-ID tracking, dock-order entries, and observers behind.
- **Failure scenario:** Repeatedly open and close per-email reader tabs, whose IDs monotonically increase. Every closed `email-reader-<uid>-<seq>` can remain in manager metadata, and minimized readers can leave dead dock entries, so page-lifetime state grows and later dock renders carry stale IDs.
- **Minimal fix direction:** Funnel full close through one cleanup primitive that removes all maps/sets/order entries and disconnects per-modal observers.

### P2-10 — A cancelled tile drag leaves stale snap state for the next gesture

- **Location:** `static/js/tileManager.js:244-292`
- **Defect:** Global tiling tracks `pointerdown/move/up` but never handles `pointercancel`, lost capture, blur, or a pointer release outside the page.
- **Failure scenario:** Drag a modal toward an edge and let the browser cancel the pointer sequence. `_tracking`, `_activeZone`, and the ghost remain; a later header click/release can snap the wrong modal to the stale zone even without a new drag.
- **Minimal fix direction:** Use pointer capture and one shared finish/cancel handler for `pointerup`, `pointercancel`, `lostpointercapture`, and window blur that always clears tracking, zone, and ghost.

### P2-11 — Importing a small `core` helper can initialize the whole database and LLM stack

- **Location:** `core/__init__.py:12-30`, `core/database.py:2402-2405`
- **Defect:** Package import eagerly loads heavyweight modules, and importing `core.database` immediately runs every database migration.
- **Failure scenario:** A test or utility imports `core.atomic_io` or another submodule; Python initializes `core/__init__.py`, pulls in LLM/session code, and can open/migrate the real configured database before the caller intended any application startup. Existing tests have to stub the package to avoid that behavior.
- **Minimal fix direction:** Make package initialization side-effect-free and call `init_db()` only from an explicit application startup lifecycle.

### P2-12 — Sensitive JSON files do not enforce owner-only permissions

- **Location:** `core/atomic_io.py:21-45`, `core/auth.py:159-166`, `core/auth.py:228-229`
- **Defect:** Atomic writes use ordinary `open("w")` and inherit the process umask rather than enforcing a secure mode for authentication/session files.
- **Failure scenario:** On a multi-account host with a common `022` umask, newly created `auth.json` and `sessions.json` can be mode `0644`; another local account can read authentication metadata and raw browser session tokens.
- **Minimal fix direction:** Support secure atomic writes using mode `0600`, enforce that mode on existing sensitive destinations, and keep non-secret configuration on the ordinary path.

### P2-13 — The “market brief” voice command speaks success even when the server rejects it

- **Location:** `static/sntnl/js/voiceCommands.js:65-72`, `static/sntnl/js/voiceCommands.js:105-114`, `static/shared/voiceCore.js:720-729`, `routes/sntnl_hud_routes.py:614-626`
- **Defect:** The command fire-and-forgets `fetch()` and ignores `response.ok`, while the shared voice core immediately speaks the positive acknowledgement.
- **Failure scenario:** A briefing is already running (409) or fails (503). `fetch()` still resolves, no catch runs, no briefing is created, and the user hears the same success-style acknowledgement as a successful run.
- **Minimal fix direction:** Await a structured `{ok, label, ack}` result for every command and speak success only after an OK response, with an explicit failure acknowledgement otherwise.

### P2-14 — Detached agent replay buffers and subscriber queues have no size bound

- **Location:** `src/agent_runs.py:25-52`, `src/agent_runs.py:158-204`
- **Defect:** Every SSE event is retained in a list for the entire run and copied into an unbounded queue for each subscriber.
- **Failure scenario:** A long multi-round agent streams a large document/tool trace while a client reads slowly. The replay list and that subscriber’s queue grow without a byte/event cap; eviction starts only after the run becomes terminal and has no subscribers.
- **Minimal fix direction:** Bound replay by bytes/events, coalesce replace-style events such as document deltas, use bounded subscriber queues, and reconstruct older history from persisted messages rather than an unlimited live log.

### P3-01 — Briefing links encode spaces as a closing parenthesis

- **Location:** `services/briefing/security.py:113-121`
- **Defect:** `sanitize_url_for_md()` replaces both `)` and whitespace with `%29`.
- **Failure scenario:** A valid source URL containing an unescaped space is rendered with `%29` at that position, producing a link to the wrong address instead of an encoded `%20`/quoted URL.
- **Minimal fix direction:** Percent-encode the URL by component with a standard URL quoting function and handle the Markdown closing-parenthesis case separately.

## API ↔ JavaScript contract drift

| Server/API side | JavaScript assumption | Wrong outcome | Finding |
|---|---|---|---|
| Agent loop emits standalone `ui_control` and repeats it in `tool_output` | `chat.js` applies both forms | One UI action runs twice; reply drafts can duplicate | P1-07 |
| `open_panel` accepts Settings, Skills, Sessions/Chats | Handler guesses missing element IDs and calls session library without `tab: 'chats'` | No action, or Documents opens instead of Chats | P1-08 |
| `toggle document_editor` returns success | Toggle map has no `document_editor` target/consumer | Stored value changes but the editor does not | P1-08 |
| STT stats report browser provider as `available` | Shared voice core treats `available` as upload-endpoint readiness | UI says READY, then `/api/stt/transcribe` returns 500 | P1-09 |
| TTS stats report browser provider as `available` | HUD voice always POSTs server synthesis | Ack synthesis returns 500 and plays nothing | P1-09 |
| Agent loop emits `agent_prep`, `tool_progress`, `budget_exceeded` | Browser has handlers for all three | Chat-route whitelist discards them before the browser | P2-01 |
| Briefing endpoint uses 409/503 for busy/failure | Voice command treats any resolved fetch as success | User hears success despite no briefing | P2-13 |

## Checked and sound

The following reviewed seams were internally coherent apart from the findings above:

- **Agent/tools:** `ToolPolicy` is enforced both when schemas are selected and again before execution; admin/public tool gates and workspace/path confinement reject disallowed calls; converted native calls are aligned with their tool results before the next model round; provider streams generally use explicit HTTP timeouts and async response contexts.
- **Core authentication:** first-run setup has a real check-and-write mutex; reserved synthetic usernames are rejected/migrated; password/user deletion revokes sessions/tokens; the internal-tool bypass requires the matching secret and trusted loopback path. Standard CORS preflight and security-header handling were coherent.
- **Database/session hygiene:** examined ordinary `SessionLocal` call sites generally close in `finally` or context managers. Single-writer atomic I/O preserves the live target with flush, `fsync`, and replace; the defects are concurrency and permissions, not the normal single-writer replace sequence.
- **Monitoring:** `/api/monitoring/snapshot` returns the `{available, sample, history}` shape consumed by `static/sntnl/js/system.js`; history is a bounded deque; stream subscribers are decremented in `finally`; heartbeat/sample event shapes match the HUD. The blocking sampler is the material defect.
- **Shell/terminal:** live shell endpoints are admin-gated. The long-lived HUD terminal’s normal close path uses a process group, escalating from graceful shutdown to kill and reaping the child; the identified terminal defect is input writing, while route-local shell streaming has the separate cleanup defects above.
- **Other sampled route/client contracts:** market quotes/chart/terminal payloads match their active consumers; research start uses `{query}` consistently; active archive restore uses `/unarchive`; active PDF export saves then uses the GET-only export route. STT WebSocket proxy framing (`partial`/`final`) matches `voiceCore`; the partial-inference scheduling bug is on the remote worker.
- **Frontend state:** the tile safe-rectangle/snap/reclamp calculations and modal minimize/restore main state machine were coherent outside their cancellation/close-cleanup findings. The service worker correctly excludes `/api` and uses network-first behavior for controlled JS/CSS.

Focused validation was run with bytecode and pytest cache writes disabled. One group covering shell, monitoring, briefing, STT, market, and related routes passed **131 tests**; a second covering agent loop, auth, atomic I/O, sessions, calendar, shell service, STT, and TTS passed **138 tests**. These green tests make the missing migration, cancellation, concurrency, and end-to-end contract coverage visible; no service was started, stopped, or restarted, and no network call was made.
