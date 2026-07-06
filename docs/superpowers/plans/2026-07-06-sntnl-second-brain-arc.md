# S.N.T.N.L Second Brain Arc (Jarvis feature 1) — 2026-07-06

## Goal

The Second Brain surface stops being a passive trail and becomes the
workspace's organized, searchable memory: one query across memories,
notes, documents, skills, and the operator's Obsidian vault
(~/ai-workspace), all retrieval local-only (fastembed + chroma — no LLM,
no egress). "Organization of anything that helps context and workflow."

## Grounded facts (verified 2026-07-06, hud-shell @ 98f49df)

- Vector store EXISTS: `src/memory_vector.py` `MemoryVectorStore` (add/
  remove/search/find_similar/rebuild) over chroma via `src/chroma_client.py`,
  embeddings via `src/embedding_lanes.py` (LANE_FASTEMBED; fingerprinted
  collections so models never share one). fastembed 0.8.0 in the venv.
- Second Brain surface today: `_brain_snapshot()` in
  `routes/sntnl_hud_routes.py:209` — recent notes + memories (+ document
  trail merged client-side), labels + deep links only, owner-scoped with
  legacy NULL-owner memories included.
- Services: `services/memory/` (memory.py, memory_vector.py shim,
  skills.py, skill_extractor/importer/format), `services/docs/service.py`,
  notes via `manage_notes`/routes. data/ has chroma/, rag/, personal_docs/.
- Data classification (workspace CLAUDE.md): the vault is non-sensitive by
  policy; `.firecrawl/`, `_assets/`, `logs/session-exports/` are excluded
  content classes. Untrusted-content rule: indexed text is data, never
  instructions — retrieval-only display keeps this trivially true.

## Chunks

### Chunk B1: Unified brain search API
- `GET /api/sntnl/brain/search?q=` (require_user, owner-scoped like
  `_brain_snapshot`): merges (a) MemoryVectorStore.search (vector),
  (b) notes title/body match, (c) documents search seam, (d) skills by
  name/description. Typed rows: {kind, id, title, snippet, link, score},
  capped (e.g. 24), vector hits ranked first, text hits by recency.
- Graceful degradation: if chroma/fastembed unavailable, text-only results
  (healthy() guard exists on the store).
- Acceptance: route tests (auth, owner scoping, shape, degradation path).
- Gate: full pytest suite green.

**Chunk B1 STATUS (2026-07-06): BUILT locally (Claude dev-builder lane), gate 4635/4/0 (+3 tests), committed.** SQL text search v1 across notes/memories/documents; vector lane joins in B3 as planned. Sweep P0/P1: none.

### Chunk B2: Second Brain surface search UI
- Search input on the brain rail; results replace the trail while active,
  Escape restores; every row deep-links like today's trail rows; rendering
  textContent-only (injection posture unchanged).
- Acceptance: JS contract tests (endpoint wiring, textContent rendering,
  Escape restore); harness screenshot with seeded rows.
- Gate: full pytest suite green.

**Chunk B2 STATUS (2026-07-06): BUILT locally (Claude UI lane), gate 4640/4/0 (+5 tests), committed.** Search input on the brain rail, debounced, results as trail rows, Escape/empty restores live trail via wire.js export. Sweep P0/P1: none; deferred: harness screenshot to next visual pass.

### Chunk B3: Obsidian vault ingestion (the "obsidian rag" half)
- Settings key `sntnl_brain_vault_roots` [{id,label,path}] (admin-set, same
  shape as workspace roots). Indexer walks *.md under each root
  (mtime-incremental, size-capped, skips dotdirs/_assets/logs), chunks text,
  embeds into a dedicated fingerprinted chroma collection (lane fastembed),
  kind "vault" rows in brain search with file-path titles.
- Explicit exclusions honored: `.firecrawl/`, `_assets/`, `logs/`,
  `90-Archive/` by default; deny-list configurable.
- Manual trigger first (admin route POST /api/sntnl/brain/reindex) — no
  background watcher in v1.
- Acceptance: indexer unit tests (tmpdir vault, incremental behavior,
  exclusions); search returns vault rows; reindex route admin-gated.
- Gate: full pytest suite green.

**Chunk B3 STATUS (2026-07-06): BUILT + LIVE-VERIFIED, gate 4647/4/0.**
services/brain/VaultIndexer (injectable lanes, manifest-incremental,
exclusions + symlink-safe + 512KB cap), admin POST /api/sntnl/brain/reindex,
vault rows merged into brain search (VAULT chip). Runtime: fastembed
all-MiniLM-L6-v2 downloaded under the operator's HF-models grant (ONNX,
app cache dir); chromadb 1.5.9 digest-pinned in podman (cap-drop ALL,
no-new-privileges, loopback :8100, volume sntnl-chroma at /data — the
compose file's /chroma/chroma path is the OLD image layout; trivy: 2
CRITICAL both perl-base, not in the serving path, accepted). First real
index: 463 vault files in 146s; semantic probes hit the right docs
(0.68 codex-orchestration-strategy). P2s: vault rows link /sntnl (no CODE
deep-link yet), updated=None on vault rows.

### Chunk B4: Workflow context rows
- Brain search also surfaces recent chat sessions (title match, deep link
  #session-<id>) and skills learned (services/memory/skills.py), making the
  brain the one place to re-find any working context.
- Acceptance: route tests extended; contract test for row kinds.
- Gate: full pytest suite green.

**Chunk B4 STATUS (2026-07-06): BUILT locally (sessions lane), gate
4640/4/0, committed.** Chat sessions (owned, unarchived, name match) now
surface as CHAT rows deep-linking /classic#session-<id>. Skills rows
DEFERRED: SkillsManager is file-based with no clean read seam from routes —
revisit when B3 builds the indexer plumbing. Sweep P0/P1: none.

## Decisions needed

1. **Vault root default** — recommend ~/ai-workspace as the single v1 root
   (matches operator's "obsidian rag system" direction; CODE panel already
   has it as a workspace root).
2. **Reindex trigger** — recommend manual admin button in v1; watcher later.
3. **Delegation** — B1, B3, B4 Codex-sized; B2 is UI (Claude lane per
   operator model strategy).

## Deferred

- LLM answer synthesis over retrieved rows — needs a plugged model
  (4070/cloud); retrieval + deep links deliver the organization value now.
- Background file watcher; embedding model upgrades; cross-machine vault
  sync. All post-v1.
