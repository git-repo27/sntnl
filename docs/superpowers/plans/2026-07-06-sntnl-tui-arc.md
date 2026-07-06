# S.N.T.N.L Sub-project F — standalone terminal TUI — 2026-07-06

## Goal

The deferred last sub-project, now operator-ordered: a terminal-native
S.N.T.N.L client (`sntnl tui`) for SSH sessions — vitals, brain search,
market + daily brief, intents/agent status in a Textual UI against the
existing local API. Read-heavy surfaces + a few safe actions; the web
HUD remains the full face (voice/orb/CODE stay browser-only by nature).
Works on the ThinkPad directly and over plain `ssh thinkpad` with no
tunnel — the TUI talks to 127.0.0.1:7000 from the app's own machine.

## Grounded facts (verified 2026-07-06, hud-shell @ a380357)

- Auth: Bearer `ody_…` API tokens authenticate any route with a real
  owner stamped (src/auth_helpers.py:16-40); tokens are created in the
  classic UI (routes/api_token_routes.py: POST /api/tokens, admin).
  Cookie login also possible but tokens are the right TUI fit.
- Read endpoints the TUI consumes (all require_user, JSON):
  GET /api/monitoring/snapshot · GET /api/sntnl/state ·
  GET /api/sntnl/intents · GET /api/sntnl/brain/search?q= ·
  GET /api/market/quotes · GET /api/stt/stats · GET /api/tts/stats
- Action endpoints: POST /api/sntnl/brief/run (require_user).
- httpx already in the venv (used by the app itself). New deps to pin:
  textual==8.2.8, plotext==5.3.2 (both MIT, adopted from the gated
  candidate list 2026-07-06 — ledger updated in the vault specs doc).
- `sntnl` CLI exists at packaging/sntnl (installed to ~/.local/bin);
  contract test tests/test_sntnl_cli_contract.py pins its verbs.
- Test conventions: pytest, content-contract tests for non-Python
  surfaces, stubbed-engine unit tests (e.g. test_tts_onnx_latency.py).

## Chunks

### Chunk F1: TUI core — app, client, auth, vitals
- New package `tui/` in-repo: Textual App with a status bar (connection,
  latency), VITALS screen (monitoring snapshot: cpu/mem/disk/net +
  plotext sparklines rendered into a Textual widget), STATE screen
  (sntnl state + intents with phase badges).
- Thin API client (httpx): base URL from SNTNL_URL (default
  http://127.0.0.1:7000), token from SNTNL_TOKEN env or
  ~/.config/sntnl/token file (0600, read once); clear offline/401
  states in the UI, auto-retry with backoff, no crash on server absence.
- Deps: textual==8.2.8, plotext==5.3.2 pinned in requirements-optional
  with a comment; installed into .venv.
- Tests: client unit tests with a stubbed transport (httpx.MockTransport)
  — auth header, timeout, error mapping; snapshot/state parsers; NO
  live-server dependence. Textual app importable + compose smoke test.
- Gate: full pytest suite green.

### Chunk F2: brain + market surfaces, CLI wiring, docs
- BRAIN screen: search input → GET brain/search rows (kind chips, deep
  info), read-only. MARKET screen: quotes table + plotext mini-chart +
  `b` keybind → POST brief/run with confirmation toast.
- `sntnl tui` subcommand in packaging/sntnl (execs .venv python -m tui
  from the repo path; degrade with a clear message if deps missing);
  contract test updated for the new verb.
- Keybinds: 1-4 screens, q quit, r refresh; footer help. Respect
  NO_COLOR.
- Docs: SNTNL.md TUI section + ARCHITECTURE.md refresh (voice/CLI/TUI).
- Gate: full pytest suite green.

## Decisions needed

1. Token bootstrap: recommend operator creates one API token in the
   classic UI (settings → API tokens) and drops it in ~/.config/sntnl/token
   on the ThinkPad — one-time, no code needed. (Alt: TUI login flow —
   deferred, more surface for no gain on a one-user system.)
2. Delegation: F1 and F2 both Codex-sized (usage granted 2026-07-06);
   Claude reviews diffs, runs gates, commits; TUI visual taste pass =
   Claude after F2.

## Deferred

- Live terminal dock inside the TUI (you are already in a terminal).
- Voice/orb/CODE surfaces (browser-only by nature).
- WebSocket live streams (SSE/WS parity) — v1 polls; revisit if the
  polling feels laggy over SSH.
