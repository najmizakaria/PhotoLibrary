"""Persistent USearch HNSW cosine vector index synchronized with SQLite `media_vectors`."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from usearch.index import Index

from ..db.connection import DatabaseManager


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class VectorStore:
    """Thread-safe local HNSW vector index mapping UUID `media_id` <-> int64 USearch keys."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        index_path: Path,
        ndim: int = 768,
    ) -> None:
        self._db = db
        self._index_path = index_path
        self._ndim = ndim
        self._lock = threading.RLock()
        self._index = Index(ndim=ndim, metric="cos", dtype="f16")
        self._load_if_exists()

    @property
    def index_path(self) -> Path:
        return self._index_path

    @property
    def ndim(self) -> int:
        return self._ndim

    def _load_if_exists(self) -> None:
        if self._index_path.is_file():
            try:
                self._index.load(str(self._index_path))
            except Exception:
                # Corrupt or mismatched dimension file: start fresh cleanly
                self._index = Index(ndim=self._ndim, metric="cos", dtype="f16")

    def count(self) -> int:
        with self._lock:
            return int(len(self._index))

    def upsert_embeddings(
        self,
        items: list[tuple[str, np.ndarray]],
        *,
        model_ver: str,
    ) -> int:
        """Insert or update normalized embedding vectors and persist to SQLite + USearch."""
        if not items:
            return 0

        now = _utc_now()
        with self._lock:
            with self._db.transaction() as conn:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(vector_key), 0) FROM media_vectors;"
                ).fetchone()
                next_key = int(max_row[0]) + 1

                keys_to_add: list[int] = []
                vecs_to_add: list[np.ndarray] = []

                for media_id, vec in items:
                    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
                    if arr.shape[0] != self._ndim:
                        raise ValueError(
                            f"Vector dimension mismatch: expected {self._ndim}, got {arr.shape[0]}"
                        )
                    norm = float(np.linalg.norm(arr))
                    if norm > 0:
                        arr = arr / norm

                    existing = conn.execute(
                        "SELECT vector_key FROM media_vectors WHERE media_id = ?;",
                        (media_id,),
                    ).fetchone()
                    if existing is not None:
                        vkey = int(existing["vector_key"])
                        if vkey in self._index:
                            self._index.remove(vkey)
                    else:
                        vkey = next_key
                        next_key += 1

                    keys_to_add.append(vkey)
                    vecs_to_add.append(arr)

                    conn.execute(
                        """
                        INSERT INTO media_vectors (media_id, vector_key, model_ver, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(media_id) DO UPDATE SET
                            vector_key = excluded.vector_key,
                            model_ver = excluded.model_ver,
                            updated_at = excluded.updated_at;
                        """,
                        (media_id, vkey, model_ver, now),
                    )
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET embed_state = 'done', embed_model_ver = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (model_ver, now, media_id),
                    )

                if keys_to_add:
                    self._index.add(
                        np.asarray(keys_to_add, dtype=np.uint64),
                        np.vstack(vecs_to_add),
                    )
            self.save()
        return len(items)

    def remove_media(self, media_id: str) -> bool:
        with self._lock:
            with self._db.transaction() as conn:
                row = conn.execute(
                    "SELECT vector_key FROM media_vectors WHERE media_id = ?;",
                    (media_id,),
                ).fetchone()
                if row is None:
                    return False
                vkey = int(row["vector_key"])
                if vkey in self._index:
                    self._index.remove(vkey)
                conn.execute("DELETE FROM media_vectors WHERE media_id = ?;", (media_id,))
            self.save()
            return True

    def remove_keys(self, vector_keys: list[int]) -> int:
        if not vector_keys:
            return 0
        removed = 0
        with self._lock:
            for key in vector_keys:
                if key in self._index:
                    self._index.remove(key)
                    removed += 1
            if removed:
                self.save()
        return removed

    def search(
        self,
        query_vector: np.ndarray,
        *,
        top_k: int = 100,
        candidate_media_ids: set[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Search cosine similarity returning `[(media_id, cosine_similarity), ...]` DESC."""
        with self._lock:
            total_indexed = len(self._index)
            if total_indexed == 0:
                return []

            q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
            norm = float(np.linalg.norm(q))
            if norm > 0:
                q = q / norm

            # Over-fetch when filtering against a SQL candidate subset
            fetch_k = (
                min(total_indexed, max(top_k * 5, 250))
                if candidate_media_ids is not None
                else min(total_indexed, top_k)
            )
            matches = self._index.search(q, fetch_k)
            raw_keys = [int(k) for k in matches.keys]
            raw_dists = [float(d) for d in matches.distances]

        if not raw_keys:
            return []

        placeholders = ",".join("?" for _ in raw_keys)
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT vector_key, media_id FROM media_vectors "
                f"WHERE vector_key IN ({placeholders});",
                raw_keys,
            ).fetchall()
        key_to_mid = {int(r["vector_key"]): str(r["media_id"]) for r in rows}

        results: list[tuple[str, float]] = []
        for vkey, dist in zip(raw_keys, raw_dists, strict=False):
            mid = key_to_mid.get(vkey)
            if mid is None:
                continue
            if candidate_media_ids is not None and mid not in candidate_media_ids:
                continue
            # USearch cosine distance = 1 - cosine_similarity
            similarity = max(-1.0, min(1.0, 1.0 - dist))
            results.append((mid, round(similarity, 4)))
            if len(results) >= top_k:
                break
        return results

    def save(self) -> None:
        with self._lock:
            self._index_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._index_path.with_suffix(".usearch.tmp")
            self._index.save(str(tmp_path))
            tmp_path.replace(self._index_path)

    def clear(self) -> None:
        with self._lock:
            self._index = Index(ndim=self._ndim, metric="cos", dtype="f16")
            if self._index_path.exists():
                self._index_path.unlink(missing_ok=True)
            with self._db.transaction() as conn:
                conn.execute("DELETE FROM media_vectors;")
                conn.execute(
                    "UPDATE media_pipeline_state "
                    "SET embed_state = 'pending', embed_model_ver = NULL;"
                )
