"""
index.py — Persistent per-repo vector index for semantic similarity search.

Uses ChromaDB for storage and sentence-transformers for local embeddings.
Index is invalidated per-file via content hash, so only changed files
are re-embedded on subsequent runs (fast incremental updates).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

import chromadb
from chromadb.config import Settings

from .chunker import CodeChunk

# Try sentence-transformers (local, preferred), fall back to OpenAI embeddings
try:
    from sentence_transformers import SentenceTransformer
    _ST_AVAILABLE = True
except Exception:
    _ST_AVAILABLE = False

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

EMBED_MODEL = "all-MiniLM-L6-v2"   # 22MB, fast, good enough for code search
COLLECTION_NAME = "ctxslice_chunks"
HASH_COLLECTION_NAME = "ctxslice_hashes"


class ChunkIndex:
    """
    Persistent vector index for a single repository.

    Stored under <repo_root>/.ctxslice/index/
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.index_dir = repo_root / ".ctxslice" / "index"
        self.index_dir.mkdir(parents=True, exist_ok=True)

        self._client = chromadb.PersistentClient(
            path=str(self.index_dir),
            settings=Settings(anonymized_telemetry=False),
        )
        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        self._hash_collection = self._client.get_or_create_collection(
            name=HASH_COLLECTION_NAME,
        )
        self._model = None

    # ------------------------------------------------------------------
    # Embedding model (lazy load)
    # ------------------------------------------------------------------

    def _get_model(self):
        if self._model is None:
            if _ST_AVAILABLE:
                self._model = SentenceTransformer(EMBED_MODEL)
            else:
                raise RuntimeError("sentence-transformers unavailable. pip install sentence-transformers")
        return self._model

    # ------------------------------------------------------------------
    # Hashing helpers
    # ------------------------------------------------------------------

    def _file_hash(self, file_path: str) -> str:
        full = self.repo_root / file_path
        try:
            return hashlib.sha256(Path(full).read_bytes()).hexdigest()[:16]
        except OSError:
            return "unknown"

    def _get_stored_hash(self, file_path: str) -> Optional[str]:
        try:
            result = self._hash_collection.get(ids=[file_path])
            if result["documents"]:
                return result["documents"][0]
        except Exception:
            pass
        return None

    def _set_stored_hash(self, file_path: str, hash_val: str):
        try:
            existing = self._hash_collection.get(ids=[file_path])
            if existing["ids"]:
                self._hash_collection.update(ids=[file_path], documents=[hash_val])
            else:
                self._hash_collection.add(ids=[file_path], documents=[hash_val])
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Index management
    # ------------------------------------------------------------------

    def _indexed_files(self) -> set[str]:
        """Return all file paths currently tracked in the hash collection."""
        try:
            result = self._hash_collection.get()
            return set(result["ids"]) if result["ids"] else set()
        except Exception:
            return set()

    def purge_deleted(self, current_files: set[str]):
        """
        Remove index entries for files that no longer exist in the repo.
        Call this with the set of file paths from the current chunker pass.
        """
        indexed = self._indexed_files()
        deleted = indexed - current_files
        for fp in deleted:
            self.remove_file(fp)
            # Also remove from hash tracking
            try:
                self._hash_collection.delete(ids=[fp])
            except Exception:
                pass
        return deleted

    def clear_all(self):
        """
        Wipe both collections entirely — used by --force re-index.
        Faster and more correct than per-file removal: guarantees no
        stale entries survive regardless of what was previously indexed.
        """
        try:
            self._client.delete_collection(COLLECTION_NAME)
            self._client.delete_collection(HASH_COLLECTION_NAME)
        except Exception:
            pass
        # Recreate empty collections
        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        self._hash_collection = self._client.get_or_create_collection(
            name=HASH_COLLECTION_NAME,
        )

    def needs_reindex(self, chunks: list[CodeChunk]) -> list[CodeChunk]:
        """
        Return only chunks whose file has changed since last index.
        Also purges index entries for files deleted from the repo.
        """
        current_files = {c.file_path for c in chunks}

        # Purge deleted files before checking staleness
        self.purge_deleted(current_files)

        seen_files: set[str] = set()
        stale: list[CodeChunk] = []

        for chunk in chunks:
            fp = chunk.file_path
            if fp in seen_files:
                continue
            seen_files.add(fp)

            current_hash = self._file_hash(fp)
            stored_hash = self._get_stored_hash(fp)

            if current_hash != stored_hash:
                stale.append(chunk)

        # Return all chunks belonging to stale files
        stale_files = {c.file_path for c in stale}
        return [c for c in chunks if c.file_path in stale_files]

    def remove_file(self, file_path: str):
        """Remove all chunks for a given file from the index."""
        try:
            results = self._collection.get(where={"file_path": file_path})
            if results["ids"]:
                self._collection.delete(ids=results["ids"])
        except Exception:
            pass

    def add_chunks(self, chunks: list[CodeChunk], show_progress: bool = True):
        """Embed and store chunks. Groups by file for efficient hash updates."""
        if not chunks:
            return

        model = self._get_model()

        # Group by file
        by_file: dict[str, list[CodeChunk]] = {}
        for chunk in chunks:
            by_file.setdefault(chunk.file_path, []).append(chunk)

        for file_path, file_chunks in by_file.items():
            # Remove stale entries for this file
            self.remove_file(file_path)

            texts = [self._chunk_text(c) for c in file_chunks]
            embeddings = model.encode(texts, show_progress_bar=False).tolist()

            ids = [c.chunk_id for c in file_chunks]
            metadatas = [
                {
                    "file_path": c.file_path,
                    "start_line": c.start_line,
                    "end_line": c.end_line,
                    "language": c.language,
                    "node_type": c.node_type,
                    "name": c.name,
                    "token_estimate": c.token_estimate,
                }
                for c in file_chunks
            ]
            documents = [c.content for c in file_chunks]

            self._collection.add(
                ids=ids,
                embeddings=embeddings,
                metadatas=metadatas,
                documents=documents,
            )

            # Update hash
            self._set_stored_hash(file_path, self._file_hash(file_path))

    def _chunk_text(self, chunk: CodeChunk) -> str:
        """Text representation used for embedding (enriched with metadata)."""
        header = f"[{chunk.language}] {chunk.name or chunk.node_type} in {chunk.file_path}"
        return f"{header}\n\n{chunk.content}"

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def query(self, query_text: str, n_results: int = 50) -> list[tuple[CodeChunk, float]]:
        """
        Semantic similarity search. Returns (chunk, distance) pairs sorted
        by ascending distance (lower = more similar).
        """
        model = self._get_model()
        embedding = model.encode([query_text], show_progress_bar=False).tolist()[0]

        try:
            count = self._collection.count()
            if count == 0:
                return []
            n_results = min(n_results, count)

            results = self._collection.query(
                query_embeddings=[embedding],
                n_results=n_results,
                include=["documents", "metadatas", "distances"],
            )
        except Exception:
            return []

        output: list[tuple[CodeChunk, float]] = []

        for i, doc in enumerate(results["documents"][0]):
            meta = results["metadatas"][0][i]
            distance = results["distances"][0][i]

            chunk = CodeChunk(
                file_path=meta["file_path"],
                start_line=meta["start_line"],
                end_line=meta["end_line"],
                content=doc,
                language=meta["language"],
                node_type=meta["node_type"],
                name=meta["name"],
            )
            # cosine distance → similarity score (0-1, higher is better)
            chunk.semantic_score = max(0.0, 1.0 - distance)
            output.append((chunk, distance))

        return output

    def count(self) -> int:
        return self._collection.count()