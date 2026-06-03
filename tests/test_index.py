import importlib
import sys
import types

import pytest

from ctxslice.chunker import CodeChunk


class FakeCollection:
    def __init__(self):
        self.ids = []
        self.documents = {}
        self.metadatas = {}
        self.embeddings = {}
        self.deleted_ids = []

    def get(self, ids=None, where=None):
        if ids is not None:
            found = [item for item in ids if item in self.documents]
            return {
                "ids": found,
                "documents": [self.documents[item] for item in found],
                "metadatas": [self.metadatas.get(item) for item in found],
            }
        if where is not None:
            file_path = where["file_path"]
            found = [
                item for item in self.ids
                if self.metadatas.get(item, {}).get("file_path") == file_path
            ]
            return {"ids": found}
        return {"ids": list(self.ids), "documents": [self.documents[item] for item in self.ids]}

    def add(self, ids, documents, metadatas=None, embeddings=None):
        for idx, item in enumerate(ids):
            if item not in self.ids:
                self.ids.append(item)
            self.documents[item] = documents[idx]
            if metadatas is not None:
                self.metadatas[item] = metadatas[idx]
            if embeddings is not None:
                self.embeddings[item] = embeddings[idx]

    def update(self, ids, documents):
        for idx, item in enumerate(ids):
            self.documents[item] = documents[idx]

    def delete(self, ids):
        for item in ids:
            self.deleted_ids.append(item)
            if item in self.ids:
                self.ids.remove(item)
            self.documents.pop(item, None)
            self.metadatas.pop(item, None)
            self.embeddings.pop(item, None)

    def count(self):
        return len(self.ids)

    def query(self, query_embeddings, n_results, include):
        selected = self.ids[:n_results]
        return {
            "ids": [selected],
            "documents": [[self.documents[item] for item in selected]],
            "metadatas": [[self.metadatas[item] for item in selected]],
            "distances": [[0.25 for _ in selected]],
        }


class FakeClient:
    def __init__(self):
        self.collections = {}
        self.deleted = []

    def get_or_create_collection(self, name, metadata=None):
        return self.collections.setdefault(name, FakeCollection())

    def delete_collection(self, name):
        self.deleted.append(name)
        self.collections.pop(name, None)


class FakePersistentClientFactory:
    def __init__(self):
        self.client = FakeClient()

    def __call__(self, *args, **kwargs):
        return self.client


class FakeEmbedding:
    def tolist(self):
        return [[0.1, 0.2]]


class FakeModel:
    def encode(self, texts, show_progress_bar=False):
        return FakeEmbedding()


@pytest.fixture
def index_module(monkeypatch):
    chromadb = types.ModuleType("chromadb")
    config = types.ModuleType("chromadb.config")
    factory = FakePersistentClientFactory()
    chromadb.PersistentClient = factory
    config.Settings = lambda **_kwargs: object()
    monkeypatch.setitem(sys.modules, "chromadb", chromadb)
    monkeypatch.setitem(sys.modules, "chromadb.config", config)
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.ModuleType("sentence_transformers"))

    module = importlib.import_module("ctxslice.index")
    module = importlib.reload(module)
    module.SentenceTransformer = lambda _model: FakeModel()
    module._ST_AVAILABLE = True
    module._test_client_factory = factory
    yield module
    sys.modules.pop("ctxslice.index", None)


def make_chunk(file_path, name="chunk", content="def fn():\n    return 1\n"):
    return CodeChunk(
        file_path=file_path,
        start_line=1,
        end_line=2,
        content=content,
        language="python",
        node_type="function_definition",
        name=name,
    )


def test_needs_reindex_returns_all_chunks_for_changed_files_and_purges_deleted(index_module, tmp_path):
    existing = tmp_path / "keep.py"
    existing.write_text("old\n", encoding="utf-8")
    keep_a = make_chunk("keep.py", "a")
    keep_b = make_chunk("keep.py", "b", content="def other():\n    return 2\n")

    idx = index_module.ChunkIndex(tmp_path)
    idx._hash_collection.add(ids=["keep.py", "deleted.py"], documents=["stale", "gone"])
    stale_deleted = make_chunk("deleted.py", "gone")
    idx._collection.add(
        ids=[stale_deleted.chunk_id],
        documents=[stale_deleted.content],
        metadatas=[{"file_path": "deleted.py"}],
        embeddings=[[0.0]],
    )

    stale = idx.needs_reindex([keep_a, keep_b])

    assert stale == [keep_a, keep_b]
    assert "deleted.py" not in idx._hash_collection.ids
    assert idx._collection.ids == []


def test_add_chunks_replaces_file_entries_updates_hash_and_query_rehydrates_chunks(index_module, tmp_path):
    source = tmp_path / "app.py"
    source.write_text("def run():\n    return 1\n", encoding="utf-8")
    chunk = make_chunk("app.py", "run", source.read_text(encoding="utf-8"))

    idx = index_module.ChunkIndex(tmp_path)
    old = make_chunk("app.py", "old")
    idx._collection.add(
        ids=[old.chunk_id],
        documents=[old.content],
        metadatas=[{"file_path": "app.py"}],
        embeddings=[[0.0]],
    )

    idx.add_chunks([chunk])
    results = idx.query("run app", n_results=5)

    assert idx.count() == 1
    assert idx._collection.ids == [chunk.chunk_id]
    assert idx._hash_collection.documents["app.py"] == idx._file_hash("app.py")
    assert len(results) == 1
    assert results[0][0].file_path == "app.py"
    assert results[0][0].semantic_score == pytest.approx(0.75)


def test_clear_all_recreates_empty_collections(index_module, tmp_path):
    idx = index_module.ChunkIndex(tmp_path)
    idx._hash_collection.add(ids=["app.py"], documents=["hash"])
    idx._collection.add(
        ids=["chunk-id"],
        documents=["content"],
        metadatas=[{"file_path": "app.py"}],
        embeddings=[[0.0]],
    )

    idx.clear_all()

    assert idx.count() == 0
    assert idx._hash_collection.get()["ids"] == []
    assert index_module.COLLECTION_NAME in index_module._test_client_factory.client.deleted
    assert index_module.HASH_COLLECTION_NAME in index_module._test_client_factory.client.deleted
