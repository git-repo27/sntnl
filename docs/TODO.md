# S.N.T.N.L — TODO

Last updated: 2026-07-07 ~03:15 — cookbook hardening chunks 1+2 shipped,
voice streaming connect-watchdog shipped, main == hud-shell == 0e6699b,
service live; next = operator 4070 ollama step, then cookbook chunk 3.

## Cookbook hardening arc (2026-07-07)

Plan: `docs/superpowers/plans/2026-07-07-sntnl-model-cookbook-hardening.md`

- [x] Chunk 1 — digest pins + tensor-safe policy — d71d1aa, gate 4819/4/0
- [x] Chunk 2 — podman-first container runtime — 0e6699b, gate 4837/4/0
- [ ] Chunk 3 — target picker UX. Design decided (4070-side pull via
      tunnel job endpoint, one-way rule preserved). Needs: job-runner
      contract design → Codex chunk → 4070 deploy bundle. OWNER: Mode B
      install on the 4070 when the bundle exists.
- [ ] QA sweep over the combined hardening diff at arc close (after chunk 3).
- [ ] Standard doc set completion: BLUEPRINT.md / TOOLCHAIN.md /
      QA-SWEEP-CHECKLIST.md don't exist yet for this project (TODO+HANDOFF
      created 2026-07-07); backfill them from real state at the arc-close
      docs pass, not as filler.

## Voice latency arc — remaining

- [x] Streaming partials "silently fail" — root-caused (operator-side hop
      black-holes the WS upgrade; app code verified healthy end-to-end) +
      1.5s connect watchdog fix — 8c243d9, gate 4820/4/0.
- [ ] OWNER: 4070 converse step — ollama pull qwen2.5:7b-instruct + tunnel
      drop-in `-R 17012:127.0.0.1:11434` + ThinkPad Model-Endpoint row
      `http://127.0.0.1:17012` ("4070 LOCAL") → converse loop live.
- [ ] OWNER: next voice use in your own Firefox — check the browser console
      for `[voice] streaming unavailable...` / `window.sntnlVoiceStream`;
      that names the hop that breaks streaming on your setup (harness
      Firefox streams partials live, so the app is fine).
- [ ] ARCHITECTURE.md voice section refresh (deferred from the voice arc).
- [ ] 10 anthropic-subscription review follow-ups (pre-existing, from
      [[project-sntnl-resume]] merge-as-was).
