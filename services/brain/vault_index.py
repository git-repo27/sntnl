"""Obsidian vault ingestion for the Second Brain (arc chunk B3).

Walks the operator-configured vault roots (`sntnl_brain_vault_roots`,
same {id,label,path} shape as workspace roots), embeds markdown files
into a dedicated fingerprinted chroma collection (fastembed lane — fully
local, no LLM), and serves semantic search rows back to the brain rail.

Posture: indexed text is data, never instructions. Rows expose the file's
vault-relative path and a short snippet only. Incremental by mtime via a
JSON manifest so a reindex touches only changed/removed files. Symlinks
are not followed; dot-directories and the workspace's excluded content
classes are skipped.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

COLLECTION_NAME = "vault_docs"
MANIFEST_NAME = "vault_index_manifest.json"
MAX_FILE_BYTES = 512 * 1024
CHUNK_CHARS = 1200
MAX_CHUNKS_PER_FILE = 40
SNIPPET_CHARS = 57

# Excluded content classes (workspace CLAUDE.md) + repo/tooling noise.
EXCLUDED_DIRS = {
    ".git", ".obsidian", ".firecrawl", "_assets", "logs", "90-Archive",
    "node_modules", ".venv", "__pycache__",
}


def _chunk_text(text: str) -> List[str]:
    """Paragraph-packing chunker: greedy fill up to CHUNK_CHARS."""
    chunks: List[str] = []
    current = ""
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if len(current) + len(para) + 2 > CHUNK_CHARS and current:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
        if len(chunks) >= MAX_CHUNKS_PER_FILE:
            return chunks
    if current and len(chunks) < MAX_CHUNKS_PER_FILE:
        chunks.append(current)
    return chunks


class VaultIndexer:
    """Embeds vault markdown into the vault_docs lane and searches it."""

    def __init__(self, data_dir: str, lanes: Optional[List[Any]] = None):
        self._data_dir = data_dir
        self._manifest_path = os.path.join(data_dir, MANIFEST_NAME)
        self._lock = threading.Lock()
        self._reindexing = False
        if lanes is not None:
            self._lanes = lanes
        else:
            try:
                from src.embedding_lanes import build_embedding_lanes
                self._lanes = build_embedding_lanes(COLLECTION_NAME)
            except Exception as e:
                logger.error("vault lanes unavailable: %s", e)
                self._lanes = []

    @property
    def healthy(self) -> bool:
        return bool(self._lanes)

    @property
    def reindexing(self) -> bool:
        return self._reindexing

    # ── manifest ──

    def _load_manifest(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(self._manifest_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_manifest(self, manifest: Dict[str, Dict[str, Any]]) -> None:
        tmp = f"{self._manifest_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        os.replace(tmp, self._manifest_path)

    # ── walking ──

    @staticmethod
    def _walk_markdown(root: str) -> Dict[str, float]:
        """Relative path → mtime for every indexable .md under root."""
        found: Dict[str, float] = {}
        root = os.path.realpath(root)
        if not os.path.isdir(root):
            return found
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [
                d for d in dirnames
                if d not in EXCLUDED_DIRS and not d.startswith(".")
            ]
            for name in filenames:
                if not name.lower().endswith(".md"):
                    continue
                full = os.path.join(dirpath, name)
                try:
                    stat = os.stat(full, follow_symlinks=False)
                except OSError:
                    continue
                if not os.path.isfile(full) or stat.st_size > MAX_FILE_BYTES:
                    continue
                found[os.path.relpath(full, root)] = stat.st_mtime
        return found

    # ── indexing ──

    def reindex(self, roots: List[Dict[str, Any]]) -> Dict[str, int]:
        """Incremental reindex across all roots. Returns counters."""
        if not self.healthy:
            return {"indexed": 0, "removed": 0, "unchanged": 0, "files": 0}
        with self._lock:
            self._reindexing = True
            try:
                return self._reindex_locked(roots)
            finally:
                self._reindexing = False

    def _reindex_locked(self, roots: List[Dict[str, Any]]) -> Dict[str, int]:
        manifest = self._load_manifest()
        seen_keys: set = set()
        indexed = removed = unchanged = 0

        for root in roots or []:
            root_id = str(root.get("id") or "").strip()
            root_path = os.path.expanduser(str(root.get("path") or ""))
            if not root_id or not root_path:
                continue
            current = self._walk_markdown(root_path)
            for rel, mtime in current.items():
                key = f"{root_id}:{rel}"
                seen_keys.add(key)
                entry = manifest.get(key)
                if entry and entry.get("mtime") == mtime:
                    unchanged += 1
                    continue
                if entry:
                    self._delete_ids(entry.get("chunk_ids") or [])
                chunk_ids = self._embed_file(
                    key, os.path.join(os.path.realpath(root_path), rel), rel
                )
                manifest[key] = {"mtime": mtime, "chunk_ids": chunk_ids}
                indexed += 1

        for key in [k for k in manifest if k not in seen_keys]:
            self._delete_ids(manifest[key].get("chunk_ids") or [])
            del manifest[key]
            removed += 1

        self._save_manifest(manifest)
        return {
            "indexed": indexed,
            "removed": removed,
            "unchanged": unchanged,
            "files": len(manifest),
        }

    def _embed_file(self, key: str, full_path: str, rel: str) -> List[str]:
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError:
            return []
        chunks = _chunk_text(text)
        if not chunks:
            return []
        ids = [f"{key}#{i}" for i in range(len(chunks))]
        for lane in self._lanes:
            try:
                lane.collection.add(
                    ids=ids,
                    embeddings=lane.encode(chunks),
                    documents=chunks,
                    metadatas=[{"path": rel, "chunk": i} for i in range(len(chunks))],
                )
            except Exception as e:
                logger.warning("vault add failed in %s for %s: %s", lane.name, rel, e)
        return ids

    def _delete_ids(self, ids: List[str]) -> None:
        if not ids:
            return
        for lane in self._lanes:
            try:
                lane.collection.delete(ids=ids)
            except Exception as e:
                logger.warning("vault delete failed in %s: %s", lane.name, e)

    # ── search ──

    def search(self, query: str, k: int = 6) -> List[Dict[str, Any]]:
        """Top-k vault rows: {path, snippet, score}."""
        if not self.healthy or not query:
            return []
        best: Dict[str, Dict[str, Any]] = {}
        for lane in self._lanes:
            try:
                if lane.count() == 0:
                    continue
                results = lane.collection.query(
                    query_embeddings=lane.encode([query]),
                    n_results=min(k * 2, lane.count()),
                    include=["distances", "documents", "metadatas"],
                )
                for idx, cid in enumerate(results["ids"][0]):
                    meta = (results.get("metadatas") or [[{}]])[0][idx] or {}
                    doc = (results.get("documents") or [[""]])[0][idx] or ""
                    path = str(meta.get("path") or cid.split("#", 1)[0])
                    score = round(1.0 - results["distances"][0][idx], 4)
                    row = {
                        "path": path,
                        "snippet": " ".join(doc.split())[:SNIPPET_CHARS],
                        "score": score,
                    }
                    if path not in best or best[path]["score"] < score:
                        best[path] = row
            except Exception as e:
                logger.warning("vault search failed in %s lane: %s", lane.name, e)
        rows = sorted(best.values(), key=lambda r: -r["score"])
        return rows[:k]


_vault_indexer: Optional[VaultIndexer] = None


def get_vault_indexer(data_dir: Optional[str] = None) -> VaultIndexer:
    global _vault_indexer
    if _vault_indexer is None:
        if data_dir is None:
            from core.constants import DATA_DIR
            data_dir = DATA_DIR
        _vault_indexer = VaultIndexer(data_dir)
    return _vault_indexer
