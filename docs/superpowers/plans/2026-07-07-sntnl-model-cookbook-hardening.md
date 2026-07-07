# Model Cookbook Hardening — safe acquisition + target choice — 2026-07-07

**Goal (operator):** use the existing Cookbook to (1) download local models
safely — tensor-safe formats only, digest pins, no scripts, container runtime
podman-preferred with the workspace hardening flags — and (2) choose the
system/location the model lands on (ThinkPad vs 4070, custom cache path).
Then shop for the voice-conversation brain (a 7–8B instruct model; the voice
loop needs whisper[have] + one instruct LLM + Kokoro[have] — no
reasoning-class model, latency matters more than depth for spoken replies).

## What already exists (audited 2026-07-07 @ 4b6f6da)

- `routes/cookbook_routes.py` (~3.5k lines): HF + ollama library browsing,
  `POST /api/model/download` with **remote host + ssh_port + cache_root
  support** (download-to-4070 plumbing exists), `/api/model/serve` (llama.cpp
  / vLLM recipes / ollama sidecars), `/api/cookbook/gpus`, hwfit scoring
  (`services/hwfit`), tmux-managed background jobs, ssh-key + test-ssh.
- GGUF-centric flows (`hf-gguf-files`, gguf detection) + safetensors shard
  awareness. No `trust_remote_code` usage found.
- Container access via `src/host_docker_access` — **Docker-oriented**.

## Gaps vs the operator's safety bar

1. **No digest verification.** Nothing checks sha256 after download; no pin
   record exists.
2. **No format policy enforcement.** GGUF is preferred by flow, but nothing
   REFUSES pickle-bearing formats (.bin/.pt/.pkl) if a repo ships them.
3. **Podman.** Serving paths assume docker; workspace rule: digest-pinned
   images, `--cap-drop ALL --security-opt no-new-privileges`, podman
   preferred (precedent: chromadb + parked ollama containers on ThinkPad).
4. **Target UX.** remote/cache_root exist as API params but there is no
   clean "System: ThinkPad | 4070 · Location: <path>" picker surfaced, and
   no hwfit-per-target comparison.

## Chunks

### Chunk 1: digest pins + tensor-safe policy (server) — ✅ DONE 2026-07-07 @ d71d1aa
Codex implementation + conductor amendment: the verify step RECOMPUTES
sha256 of each blob (Codex's version only checked that a blob named by the
expected oid existed). Gate 4819/4/0. Note: a repo with no weight files at
all downloads unrestricted (no include filter) — accepted, no weights to
load; Windows runner has no verify step — accepted, both targets are Linux.

- HF downloads: fetch per-file LFS sha256 from the HF API before download;
  verify after; refuse mismatch; write/update `data/models.lock.json`
  (repo_id → files → sha256, resolved revision, timestamp, target host).
  Re-downloads verify against the lock first (pin), not just upstream.
- Ollama pulls: record the manifest digest in the same lockfile; pin on
  subsequent pulls (`model@sha256:` form when re-pulling).
- Format policy: allowlist (.gguf, .safetensors, .json, tokenizer files,
  .txt, .model); download REFUSES pickle-class artifacts (.bin, .pt, .pth,
  .pkl, .ckpt) with a clear cookbook diagnosis card offering the GGUF/
  safetensors alternative. Policy applies on BOTH local and remote targets.
- Tests: lockfile round-trip, mismatch refusal, format refusal, remote-arg
  passthrough.

### Chunk 2: podman-first serving — ✅ DONE 2026-07-07 @ 0e6699b
Codex implementation, gate 4837/4/0. Scope note discovered during
grounding: the server never generates `docker run` lines (containers are
pre-existing/parked), so "digest-pinned image refs + hardening flags" had
no application surface — chunk delivered runtime detection (podman-first,
`container_runtime` setting override), runtime-agnostic sidecar exec
generation/validation/probes/preflight, and the UI runtime seam.

- `host_docker_access` grows podman support (socket-compatible or CLI);
  runtime picker order: podman → docker, setting override.
- Serve recipes run containers digest-pinned only (image@sha256), with
  `--cap-drop ALL --security-opt no-new-privileges`, loopback binds,
  volume-scoped model dirs. ollama sidecar path gets the same treatment
  (ThinkPad precedent: parked ollama container is already podman).
- Tests: command-construction pins (flags present, digest-pinned image
  refs, no :latest), runtime fallback order.

### Chunk 3: target picker UX (cookbook UI) — ✅ DONE 2026-07-07 @ 9d7fdf7
Operator decision: **4070-side pull via tunnel** (no ThinkPad→4070 ssh;
one-way rule stands). Shipped: deploy/jobs-4070 bundle (token-gated
loopback job server, 4070 binds 17015 / tunnel publishes 17014, two job
kinds only, 2h timeout, single-job lock), ThinkPad-side pin authority +
job dispatch + status polling, System ThinkPad|4070 picker with per-target
hwfit. Codex implementation + Claude amendment. Gate 4857/4/0.
**Pin-before-pull (operator directive, same date):** every ollama download
resolves the registry manifest digest over TLS and locks it BEFORE the
first pull; locked digest wins (drift refused); pulls use the plain tag +
post-pull stored-manifest hash verify — `name@sha256:` pull syntax is
REJECTED by real ollama 0.31.1 (verified live; chunk 1's re-pull form was
broken and is replaced). 4070 pull jobs require a digest; hf.co/… refs
refused both ends.
REMAINING (OWNER, Mode B): install deploy/jobs-4070 on the 4070
(install.sh prints the token scp recipe) — until then the 4070 picker
option shows unavailable. Then arc-close QA sweep over chunks 1-3.

- "System" selector: ThinkPad (local) | 4070 (ssh target from cookbook ssh
  config) | custom; "Location" = cache_root per system with sane defaults;
  hwfit card rendered PER TARGET (the 4070's GPU vs ThinkPad CPU) so the
  operator shops with fit visible.
- Downloads to the 4070 ride the existing remote path (4070 is reachable
  FROM the app only via operator-configured ssh identity — cookbook ssh-key
  flow; note the one-way network rule: the ThinkPad initiating ssh TO the
  4070 is a policy exception that needs the operator's explicit blessing +
  a scoped key, OR downloads run 4070-side via the existing tunnel-webhook
  pattern — decide in design review at chunk start).
- Tests: UI contract pins; target plumbing to download/serve calls.

## Voice-brain shopping list (for after the hardening lands)

Ollama, digest-pinned, on the 4070 (12 GB VRAM): `qwen2.5:7b-instruct`
(default pick — fluent, fast, strong general chat), `llama3.1:8b`,
`mistral-nemo:12b` (if latency allows). Serve behind tunnel port 17012;
the converse route auto-discovers 127.0.0.1:170xx endpoints.

## Notes

- Voice hotkey configurability ALREADY SHIPPED (Voice tab + HUD VOICE
  popover — click the hotkey field, press a key). No work needed.
- Execution: chunk-per-Codex-run under the usual gate + sweep; the network
  question in chunk 3 is the one design decision needing the operator.
