"""Persistent USearch HNSW cosine vector index for timestamped video keyframes."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from usearch.index import Index

from ..db.connection import DatabaseManager


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class VideoKeyframeVectorStore:
    """Thread-safe local USearch HNSW index mapping `video_keyframes.vector_id` <-> timestamps."""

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

    def _load_if_exists(self) -> None:
        if self._index_path.is_file():
            try:
                self._index.load(str(self._index_path))
            except Exception:
                self._index = Index(ndim=self._ndim, metric="cos", dtype="f16")

    def count(self) -> int:
        with self._lock:
            return int(len(self._index))

    def upsert_video_keyframes(
        self,
        media_id: str,
        keyframes: list[tuple[int, str, np.ndarray]],
        *,
        model_ver: str,
    ) -> int:
        """Replace keyframes for `media_id`: `(timestamp_ms, frame_thumb_relpath, vector)`."""
        now = _utc_now()
        with self._lock:
            with self._db.transaction() as conn:
                old_rows = conn.execute(
                    "SELECT vector_id FROM video_keyframes WHERE media_id = ?;",
                    (media_id,),
                ).fetchall()
                for row in old_rows:
                    if row["vector_id"] is not None:
                        old_key = int(row["vector_id"])
                        if old_key in self._index:
                            self._index.remove(old_key)
                conn.execute("DELETE FROM video_keyframes WHERE media_id = ?;", (media_id,))

                max_row = conn.execute(
                    "SELECT COALESCE(MAX(vector_id), 0) FROM video_keyframes;"
                ).fetchone()
                next_key = int(max_row[0]) + 1

                keys_to_add: list[int] = []
                vecs_to_add: list[np.ndarray] = []

                for ts_ms, relpath, vec in keyframes:
                    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
                    if arr.shape[0] != self._ndim:
                        raise ValueError(
                            f"Keyframe vector dimension mismatch: expected {self._ndim}, "
                            f"got {arr.shape[0]}"
                        )
                    norm = float(np.linalg.norm(arr))
                    if norm > 0:
                        arr = arr / norm

                    vkey = next_key
                    next_key += 1
                    keys_to_add.append(vkey)
                    vecs_to_add.append(arr)

                    conn.execute(
                        """
                        INSERT INTO video_keyframes (
                            id, media_id, timestamp_ms, frame_thumb_relpath, vector_id, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        (str(uuid.uuid4()), media_id, int(ts_ms), relpath, vkey, now),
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
        return len(keyframes)

    def search(
        self,
        query_vector: np.ndarray,
        *,
        top_k: int = 80,
        candidate_media_ids: set[str] | None = None,
    ) -> list[tuple[str, int, float]]:
        """Return best-matching `[(media_id, timestamp_ms, cosine_similarity), ...]` DESC."""
        with self._lock:
            total_indexed = len(self._index)
            if total_indexed == 0:
                return []

            q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
            norm = float(np.linalg.norm(q))
            if norm > 0:
                q = q / norm

            fetch_k = min(total_indexed, max(top_k * 8, 240))
            matches = self._index.search(q, fetch_k)
            raw_keys = [int(k) for k in matches.keys]
            raw_dists = [float(d) for d in matches.distances]

        if not raw_keys:
            return []

        placeholders = ",".join("?" for _ in raw_keys)
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT vector_id, media_id, timestamp_ms FROM video_keyframes "
                f"WHERE vector_id IN ({placeholders});",
                raw_keys,
            ).fetchall()
        key_to_meta = {
            int(r["vector_id"]): (str(r["media_id"]), int(r["timestamp_ms"])) for r in rows
        }

        best_per_video: dict[str, tuple[int, float]] = {}
        for vkey, dist in zip(raw_keys, raw_dists, strict=False):
            meta = key_to_meta.get(vkey)
            if meta is None:
                continue
            mid, ts_ms = meta
            if candidate_media_ids is not None and mid not in candidate_media_ids:
                continue
            sim = round(max(-1.0, min(1.0, 1.0 - dist)), 4)
            prev = best_per_video.get(mid)
            if prev is None or sim > prev[1]:
                best_per_video[mid] = (ts_ms, sim)

        ranked = sorted(
            ((mid, ts_ms, sim) for mid, (ts_ms, sim) in best_per_video.items()),
            key=lambda item: item[2],
            reverse=True,
        )
        return ranked[:top_k]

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
                conn.execute("DELETE FROM video_keyframes;")
