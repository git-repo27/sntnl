"""VaultIndexer (second-brain arc B3): walking, exclusions, incremental
reindex, removal, and search — all with a stubbed embedding lane so tests
never touch the network or a real chroma instance."""

import os
import time

from services.brain.vault_index import VaultIndexer, _chunk_text


class _FakeCollection:
    def __init__(self):
        self.rows = {}  # id -> {"embedding", "document", "metadata"}

    def add(self, ids, embeddings, documents, metadatas):
        for i, cid in enumerate(ids):
            self.rows[cid] = {
                "embedding": embeddings[i],
                "document": documents[i],
                "metadata": metadatas[i],
            }

    def delete(self, ids):
        for cid in ids:
            self.rows.pop(cid, None)

    def count(self):
        return len(self.rows)

    def query(self, query_embeddings, n_results, include):
        ids = list(self.rows)[:n_results]
        return {
            "ids": [ids],
            "distances": [[0.25 for _ in ids]],
            "documents": [[self.rows[c]["document"] for c in ids]],
            "metadatas": [[self.rows[c]["metadata"] for c in ids]],
        }


class _FakeLane:
    name = "fastembed"

    def __init__(self):
        self.collection = _FakeCollection()

    def encode(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def count(self):
        return self.collection.count()


def _make_vault(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "70-Knowledge").mkdir()
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / "90-Archive").mkdir()
    (tmp_path / "note.md").write_text("alpha note about ember tokens")
    (tmp_path / "70-Knowledge" / "guide.md").write_text("beta guide\n\nsecond para")
    (tmp_path / ".obsidian" / "hidden.md").write_text("must not index")
    (tmp_path / "90-Archive" / "old.md").write_text("must not index either")
    (tmp_path / "image.png").write_bytes(b"\x89PNG")
    return tmp_path


def _indexer(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    return VaultIndexer(str(data_dir), lanes=[_FakeLane()])


def test_reindex_walks_markdown_and_honors_exclusions(tmp_path):
    vault = _make_vault(tmp_path / "vault")
    idx = _indexer(tmp_path)

    counts = idx.reindex([{"id": "v", "path": str(vault)}])

    assert counts["indexed"] == 2
    assert counts["files"] == 2
    docs = [r["document"] for r in idx._lanes[0].collection.rows.values()]
    assert any("alpha note" in d for d in docs)
    assert not any("must not index" in d for d in docs)


def test_reindex_is_incremental_and_removes_deleted_files(tmp_path):
    vault = _make_vault(tmp_path / "vault")
    idx = _indexer(tmp_path)
    idx.reindex([{"id": "v", "path": str(vault)}])

    # unchanged second pass
    counts = idx.reindex([{"id": "v", "path": str(vault)}])
    assert counts["indexed"] == 0
    assert counts["unchanged"] == 2

    # touch one file → only it reindexes
    target = vault / "note.md"
    target.write_text("alpha note revised")
    os.utime(target, (time.time() + 5, time.time() + 5))
    counts = idx.reindex([{"id": "v", "path": str(vault)}])
    assert counts["indexed"] == 1
    assert counts["unchanged"] == 1

    # delete a file → its chunks leave the collection
    (vault / "70-Knowledge" / "guide.md").unlink()
    counts = idx.reindex([{"id": "v", "path": str(vault)}])
    assert counts["removed"] == 1
    docs = [r["document"] for r in idx._lanes[0].collection.rows.values()]
    assert not any("beta guide" in d for d in docs)


def test_search_returns_short_snippets_with_paths(tmp_path):
    vault = _make_vault(tmp_path / "vault")
    idx = _indexer(tmp_path)
    idx.reindex([{"id": "v", "path": str(vault)}])

    rows = idx.search("ember tokens")

    assert rows
    for row in rows:
        assert set(row) == {"path", "snippet", "score"}
        assert len(row["snippet"]) <= 57
        assert row["path"].endswith(".md")


def test_unhealthy_indexer_degrades_to_noops(tmp_path):
    idx = VaultIndexer(str(tmp_path), lanes=[])
    assert idx.reindex([{"id": "v", "path": str(tmp_path)}]) == {
        "indexed": 0, "removed": 0, "unchanged": 0, "files": 0,
    }
    assert idx.search("anything") == []


def test_chunker_packs_paragraphs_and_caps():
    text = "\n\n".join(f"para {i} " + "x" * 300 for i in range(10))
    chunks = _chunk_text(text)
    assert 1 < len(chunks) <= 40
    assert all(len(c) <= 1200 + 320 for c in chunks)


def test_brain_search_merges_vault_rows(monkeypatch):
    """_vault_rows feeds the unified brain search with capped titles."""
    from routes import sntnl_hud_routes as hud_routes

    class _StubIndexer:
        healthy = True

        def search(self, query, k=6):
            return [{"path": "70-Knowledge/very-" + "long" * 30 + ".md",
                     "snippet": "ember tokens", "score": 0.91}]

    monkeypatch.setattr(
        "services.brain.get_vault_indexer", lambda *a, **k: _StubIndexer()
    )

    rows = hud_routes._vault_rows("ember")

    assert len(rows) == 1
    assert rows[0]["kind"] == "vault"
    assert len(rows[0]["title"]) <= 57
    assert rows[0]["link"] == "/sntnl"


def test_brain_search_survives_vault_indexer_failure(monkeypatch):
    from routes import sntnl_hud_routes as hud_routes

    def _boom(*a, **k):
        raise RuntimeError("chroma down")

    monkeypatch.setattr("services.brain.get_vault_indexer", _boom)

    assert hud_routes._vault_rows("anything") == []
