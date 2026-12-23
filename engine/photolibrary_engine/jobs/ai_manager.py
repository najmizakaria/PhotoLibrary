"""VRAM-safe resumable background worker for SigLIP 2 embeddings, RapidOCR, and Face Detection."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ..ai.biometric_store import BiometricStore
from ..ai.face_clustering import cluster_faces
from ..ai.faces import FaceAnalyzer
from ..ai.ocr import LocalOcrEngine
from ..ai.runtime import detect_hardware, is_running_on_battery, set_background_thread_priority
from ..ai.siglip2 import Siglip2Embedder
from ..ai.vector_store import VectorStore
from ..ai.video_vector_store import VideoKeyframeVectorStore
from ..config import UserSettings
from ..db.connection import DatabaseManager
from ..db.repository import CatalogRepository
from ..events import EventHub
from ..media.video_intel import extract_video_keyframes, generate_video_sprite
from .eta import ProgressEtaEstimator

AiJobMode = Literal["embeddings", "ocr", "faces", "videos", "all"]
AiJobState = Literal[
    "idle",
    "downloading",
    "running",
    "paused",
    "paused_battery",
    "cancelling",
    "completed",
    "failed",
]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class AiJobStats:
    stage: str = "idle"
    provider_used: str = "unloaded"
    total_pending: int = 0
    processed: int = 0
    embedded: int = 0
    ocr_processed: int = 0
    ocr_text_found: int = 0
    faces_photos_processed: int = 0
    faces_detected: int = 0
    videos_processed: int = 0
    video_sprites_generated: int = 0
    video_keyframes_indexed: int = 0
    errors_count: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    items_per_second: float | None = None
    estimated_finish_at: str | None = None
    recent_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "stage": self.stage,
            "provider_used": self.provider_used,
            "total_pending": self.total_pending,
            "processed": self.processed,
            "embedded": self.embedded,
            "ocr_processed": self.ocr_processed,
            "ocr_text_found": self.ocr_text_found,
            "faces_photos_processed": self.faces_photos_processed,
            "faces_detected": self.faces_detected,
            "videos_processed": self.videos_processed,
            "video_sprites_generated": self.video_sprites_generated,
            "video_keyframes_indexed": self.video_keyframes_indexed,
            "errors_count": self.errors_count,
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self.eta_seconds,
            "items_per_second": self.items_per_second,
            "estimated_finish_at": self.estimated_finish_at,
            "recent_errors": list(self.recent_errors),
        }


@dataclass
class AiJobSnapshot:
    state: AiJobState
    mode: AiJobMode | None
    started_at: str | None
    finished_at: str | None
    last_error: str | None
    stats: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "mode": self.mode,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_error": self.last_error,
            "stats": self.stats,
        }


class AiJobManager:
    """Runs local AI stages one model in VRAM at a time with checkpointing & battery guard."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        repository: CatalogRepository,
        thumbnails_dir: Path,
        video_previews_dir: Path,
        face_crops_dir: Path,
        vector_store: VectorStore,
        video_vector_store: VideoKeyframeVectorStore,
        biometric_store: BiometricStore,
        embedder: Siglip2Embedder,
        ocr_engine: LocalOcrEngine,
        face_analyzer: FaceAnalyzer,
        event_hub: EventHub,
        get_settings: Callable[[], UserSettings],
    ) -> None:
        self._db = db
        self._repository = repository
        self._thumbnails_dir = thumbnails_dir
        self._video_previews_dir = video_previews_dir
        self._face_crops_dir = face_crops_dir
        self._vector_store = vector_store
        self._video_vector_store = video_vector_store
        self._biometric_store = biometric_store
        self._embedder = embedder
        self._ocr_engine = ocr_engine
        self._face_analyzer = face_analyzer
        self._event_hub = event_hub
        self._get_settings = get_settings

        self._task: asyncio.Task[None] | None = None
        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()
        self._eta: ProgressEtaEstimator | None = None
        self._snapshot = AiJobSnapshot(
            state="idle",
            mode=None,
            started_at=None,
            finished_at=None,
            last_error=None,
            stats=AiJobStats().to_dict(),
        )

    @property
    def is_active(self) -> bool:
        return self._task is not None and not self._task.done()

    def get_snapshot(self) -> AiJobSnapshot:
        return self._snapshot

    def get_overview(self) -> dict[str, object]:
        hw = detect_hardware()
        settings = self._get_settings()
        with self._db.connection() as conn:
            total_photos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_items
                    WHERE media_type = 'photo' AND availability IN ('available', 'offline');
                    """
                ).fetchone()[0]
            )
            embedded_photos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_pipeline_state p
                    JOIN media_items m ON m.id = p.media_id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND p.embed_state = 'done';
                    """
                ).fetchone()[0]
            )
            ocr_photos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_pipeline_state p
                    JOIN media_items m ON m.id = p.media_id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND p.ocr_state = 'done';
                    """
                ).fetchone()[0]
            )
            faces_photos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_pipeline_state p
                    JOIN media_items m ON m.id = p.media_id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND p.face_state = 'done';
                    """
                ).fetchone()[0]
            )
            faces_detected = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM face_detections
                    WHERE assignment_source != 'user_ignored';
                    """
                ).fetchone()[0]
            )
            people_count = int(
                conn.execute("SELECT COUNT(*) FROM people WHERE is_hidden = 0;").fetchone()[0]
            )
            total_videos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_items
                    WHERE media_type = 'video'
                      AND is_live_companion = 0
                      AND availability IN ('available', 'offline');
                    """
                ).fetchone()[0]
            )
            indexed_videos = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_pipeline_state p
                    JOIN media_items m ON m.id = p.media_id
                    WHERE m.media_type = 'video'
                      AND m.availability IN ('available', 'offline')
                      AND p.embed_state = 'done';
                    """
                ).fetchone()[0]
            )
            video_sprites_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_items
                    WHERE media_type = 'video'
                      AND availability IN ('available', 'offline')
                      AND video_sprite_relpath IS NOT NULL;
                    """
                ).fetchone()[0]
            )

        return {
            "accelerator_label": hw.accelerator_label,
            "gpu_accelerated": hw.gpu_accelerated,
            "available_providers": hw.available_providers,
            "model_version": self._embedder.model_version,
            "model_downloaded": self._embedder.is_downloaded(),
            "face_model_version": self._face_analyzer.model_version,
            "face_model_downloaded": self._face_analyzer.is_downloaded(),
            "biometrics_enabled": settings.biometrics_enabled,
            "biometrics_encryption": self._biometric_store.encryption_scheme,
            "on_battery": is_running_on_battery(),
            "total_photos": total_photos,
            "embedded_photos": embedded_photos,
            "ocr_photos": ocr_photos,
            "faces_photos": faces_photos,
            "faces_detected": faces_detected,
            "people_count": people_count,
            "total_videos": total_videos,
            "indexed_videos": indexed_videos,
            "video_sprites_count": video_sprites_count,
            "video_keyframes_count": self._video_vector_store.count(),
            "indexed_vectors": self._vector_store.count(),
            "job": self._snapshot.to_dict(),
        }

    async def start(self, mode: AiJobMode = "embeddings") -> AiJobSnapshot:
        if self.is_active:
            return self._snapshot

        if mode == "faces" and not self._get_settings().biometrics_enabled:
            raise PermissionError(
                "Local Face Recognition (Biometrics) is disabled in Settings."
            )

        self._pause_event.clear()
        self._cancel_event.clear()
        self._eta = ProgressEtaEstimator()
        self._snapshot = AiJobSnapshot(
            state="running",
            mode=mode,
            started_at=_utc_now(),
            finished_at=None,
            last_error=None,
            stats=AiJobStats(stage=mode).to_dict(),
        )
        await self._event_hub.publish("ai.started", self._snapshot.to_dict())

        loop = asyncio.get_running_loop()
        estimatable_stages = {"embeddings", "ocr", "faces", "videos", "video_faces"}

        def _publish(event_type: str, stats: AiJobStats, state: AiJobState | None = None) -> None:
            if state is not None:
                self._snapshot.state = state

            if self._eta is not None:
                cur_state = self._snapshot.state
                if cur_state in ("downloading", "paused", "paused_battery"):
                    snap = self._eta.pause()
                else:
                    self._eta.resume()
                    can_estimate = (
                        cur_state == "running"
                        and stats.stage in estimatable_stages
                        and stats.total_pending > 0
                    )
                    snap = self._eta.update(
                        completed=stats.processed,
                        total=stats.total_pending,
                        stage=stats.stage,
                        estimatable=can_estimate,
                    )
                stats.elapsed_seconds = snap.elapsed_seconds
                stats.eta_seconds = snap.eta_seconds
                stats.items_per_second = snap.items_per_second
                stats.estimated_finish_at = snap.estimated_finish_at

            self._snapshot.stats = stats.to_dict()
            payload = self._snapshot.to_dict()

            def _fire(etype: str = event_type, data: dict[str, object] = payload) -> None:
                asyncio.create_task(self._event_hub.publish(etype, data))

            loop.call_soon_threadsafe(_fire)

        async def _runner() -> None:
            stats = AiJobStats(stage=mode)
            try:
                await asyncio.to_thread(self._run_pipeline_sync, mode, stats, _publish)
                if self._eta is not None:
                    done_snap = self._eta.finish()
                    stats.elapsed_seconds = done_snap.elapsed_seconds
                    stats.eta_seconds = 0.0
                    stats.items_per_second = done_snap.items_per_second
                    stats.estimated_finish_at = done_snap.estimated_finish_at
                self._snapshot.stats = stats.to_dict()
                self._snapshot.finished_at = _utc_now()
                self._snapshot.state = "idle" if self._cancel_event.is_set() else "completed"
                await self._event_hub.publish("ai.completed", self._snapshot.to_dict())
            except Exception as exc:
                self._snapshot.finished_at = _utc_now()
                self._snapshot.state = "failed"
                self._snapshot.last_error = str(exc)
                await self._event_hub.publish("ai.failed", self._snapshot.to_dict())
            finally:
                # Guarantee GPU VRAM & RAM are released after every job
                self._embedder.unload_vision()
                self._ocr_engine.unload()
                self._face_analyzer.unload()

        self._task = asyncio.create_task(_runner())
        return self._snapshot

    def _check_control(
        self,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> bool:
        notified_battery = False
        while True:
            if self._cancel_event.is_set():
                return True

            settings = self._get_settings()
            on_battery_pause = settings.pause_on_battery and is_running_on_battery()
            if on_battery_pause:
                if not notified_battery:
                    notified_battery = True
                    publish("ai.paused", stats, "paused_battery")
                time.sleep(1.0)
                continue
            elif notified_battery:
                notified_battery = False
                publish("ai.resumed", stats, "running")

            if self._pause_event.is_set():
                time.sleep(0.15)
                continue

            return False

    def _resolve_photo_image_path(self, row: dict[str, object]) -> Path | None:
        """Prefer cached `_md.webp` (fast & offline-safe), else `_sm.webp` or original."""
        for col in ("thumb_md_relpath", "thumb_sm_relpath"):
            rel = row.get(col)
            if rel:
                candidate = self._thumbnails_dir / str(rel)
                if candidate.is_file():
                    return candidate
        ref = self._repository.get_media_file_ref(str(row["id"]))
        if ref is not None:
            return self._repository.resolve_original_path(ref)
        return None

    def _run_pipeline_sync(
        self,
        mode: AiJobMode,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> None:
        set_background_thread_priority()
        settings = self._get_settings()
        self._embedder.set_max_cpu_threads(settings.max_worker_threads)
        self._ocr_engine.set_max_cpu_threads(settings.max_worker_threads)
        self._face_analyzer.set_max_cpu_threads(settings.max_worker_threads)

        if mode in ("embeddings", "all"):
            self._run_embeddings_stage(stats, publish)
            self._embedder.unload_vision()

        if self._cancel_event.is_set():
            return

        if mode in ("ocr", "all"):
            self._run_ocr_stage(stats, publish)
            self._ocr_engine.unload()

        if self._cancel_event.is_set():
            return

        if mode == "faces" or (mode == "all" and settings.biometrics_enabled):
            self._run_faces_stage(stats, publish)
            self._face_analyzer.unload()

        if self._cancel_event.is_set():
            return

        if mode in ("videos", "all"):
            self._run_videos_stage(stats, publish)
            self._embedder.unload_vision()
            self._face_analyzer.unload()

    def _run_embeddings_stage(
        self,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> None:
        stats.stage = "embeddings"
        if not self._embedder.is_downloaded():
            publish("ai.downloading", stats, "downloading")
            self._embedder.ensure_downloaded()
            publish("ai.progress", stats, "running")

        with self._db.connection() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT m.id, m.file_name, m.thumb_md_relpath, m.thumb_sm_relpath
                    FROM media_items m
                    JOIN media_pipeline_state p ON p.media_id = m.id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND (p.embed_state IN ('pending', 'failed')
                           OR p.embed_model_ver IS NULL
                           OR p.embed_model_ver != ?)
                    ORDER BY m.captured_at_utc DESC;
                    """,
                    (self._embedder.model_version,),
                ).fetchall()
            ]

        stats.total_pending = len(rows)
        publish("ai.progress", stats, "running")
        if not rows:
            return

        settings = self._get_settings()
        batch_size = (
            4
            if settings.resource_profile == "quiet"
            else (12 if settings.resource_profile == "turbo" else 8)
        )

        for start_idx in range(0, len(rows), batch_size):
            if self._check_control(stats, publish):
                return

            chunk = rows[start_idx : start_idx + batch_size]
            valid_ids: list[str] = []
            valid_paths: list[Path] = []
            for row in chunk:
                img_path = self._resolve_photo_image_path(row)
                if img_path is not None:
                    valid_ids.append(str(row["id"]))
                    valid_paths.append(img_path)
                else:
                    stats.processed += 1

            if not valid_paths:
                publish("ai.progress", stats, None)
                continue

            try:
                vectors = self._embedder.embed_images(valid_paths)
                stats.provider_used = self._embedder.vision_provider_used
                self._vector_store.upsert_embeddings(
                    list(zip(valid_ids, vectors, strict=True)),
                    model_ver=self._embedder.model_version,
                )
                stats.embedded += len(valid_ids)
                stats.processed += len(valid_ids)
            except Exception as exc:
                stats.errors_count += len(valid_ids)
                stats.processed += len(valid_ids)
                stats.recent_errors.append(f"Embedding batch error: {exc}")
                if len(stats.recent_errors) > 30:
                    stats.recent_errors.pop(0)
                now = _utc_now()
                with self._db.transaction() as conn:
                    conn.executemany(
                        """
                        UPDATE media_pipeline_state
                        SET embed_state = 'failed', last_error = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        [(str(exc), now, mid) for mid in valid_ids],
                    )

            publish("ai.progress", stats, None)
            cur_profile = self._get_settings().resource_profile
            if cur_profile == "quiet":
                time.sleep(0.12)
            elif cur_profile == "balanced":
                time.sleep(0.025)

    def _run_ocr_stage(
        self,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> None:
        stats.stage = "ocr"
        with self._db.connection() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT m.id, m.file_name, m.thumb_md_relpath, m.thumb_sm_relpath
                    FROM media_items m
                    JOIN media_pipeline_state p ON p.media_id = m.id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND p.ocr_state IN ('pending', 'failed')
                    ORDER BY m.captured_at_utc DESC;
                    """
                ).fetchall()
            ]

        stats.total_pending = len(rows)
        stats.processed = 0
        publish("ai.progress", stats, "running")
        if not rows:
            return

        for row in rows:
            if self._check_control(stats, publish):
                return

            mid = str(row["id"])
            img_path = self._resolve_photo_image_path(row)
            now = _utc_now()
            if img_path is None:
                stats.processed += 1
                continue

            try:
                extracted = self._ocr_engine.extract_text(img_path)
                stats.provider_used = self._ocr_engine.provider_used
                with self._db.transaction() as conn:
                    conn.execute(
                        "UPDATE media_items SET ocr_text = ?, updated_at = ? WHERE id = ?;",
                        (extracted or None, now, mid),
                    )
                    conn.execute(
                        "UPDATE media_fts SET ocr_text = ? WHERE media_id = ?;",
                        (extracted, mid),
                    )
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET ocr_state = 'done', updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (now, mid),
                    )
                stats.ocr_processed += 1
                if extracted:
                    stats.ocr_text_found += 1
            except Exception as exc:
                stats.errors_count += 1
                stats.recent_errors.append(f"{row['file_name']}: {exc}")
                if len(stats.recent_errors) > 30:
                    stats.recent_errors.pop(0)
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET ocr_state = 'failed', last_error = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (str(exc), now, mid),
                    )
            finally:
                stats.processed += 1
                if stats.processed % 5 == 0 or stats.processed == stats.total_pending:
                    publish("ai.progress", stats, None)
                cur_profile = self._get_settings().resource_profile
                if cur_profile == "quiet":
                    time.sleep(0.12)
                elif cur_profile == "balanced":
                    time.sleep(0.03)

    def _run_faces_stage(
        self,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> None:
        stats.stage = "faces"
        if not self._face_analyzer.is_downloaded():
            publish("ai.downloading", stats, "downloading")
            self._face_analyzer.ensure_downloaded()
            publish("ai.progress", stats, "running")

        with self._db.connection() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT m.id, m.file_name, m.thumb_md_relpath, m.thumb_sm_relpath
                    FROM media_items m
                    JOIN media_pipeline_state p ON p.media_id = m.id
                    WHERE m.media_type = 'photo'
                      AND m.availability IN ('available', 'offline')
                      AND (p.face_state IN ('pending', 'failed')
                           OR p.face_model_ver IS NULL
                           OR p.face_model_ver != ?)
                    ORDER BY m.captured_at_utc DESC;
                    """,
                    (self._face_analyzer.model_version,),
                ).fetchall()
            ]

        stats.total_pending = len(rows)
        stats.processed = 0
        publish("ai.progress", stats, "running")

        pending_biometrics: dict[str, object] = {}
        self._face_crops_dir.mkdir(parents=True, exist_ok=True)

        for row in rows:
            if self._check_control(stats, publish):
                break

            mid = str(row["id"])
            img_path = self._resolve_photo_image_path(row)
            now = _utc_now()
            if img_path is None:
                stats.processed += 1
                continue

            try:
                detected = self._face_analyzer.analyze_image(img_path)
                stats.provider_used = self._face_analyzer.provider_used

                face_db_rows: list[tuple[object, ...]] = []
                for face in detected:
                    face_id = str(uuid.uuid4())
                    emb_ref = face_id
                    pending_biometrics[emb_ref] = face.embedding

                    crop_path = self._face_crops_dir / f"{face_id}.webp"
                    tmp_crop = crop_path.with_suffix(".webp.tmp")
                    face.crop_image.save(tmp_crop, format="WEBP", quality=82, method=4)
                    tmp_crop.replace(crop_path)

                    face_db_rows.append(
                        (
                            face_id,
                            mid,
                            face.bbox_x,
                            face.bbox_y,
                            face.bbox_w,
                            face.bbox_h,
                            face.det_confidence,
                            face.quality_score,
                            emb_ref,
                            now,
                            now,
                        )
                    )

                with self._db.transaction() as conn:
                    # Remove only stale 'auto' detections if reprocessing a photo
                    conn.execute(
                        "DELETE FROM face_detections "
                        "WHERE media_id = ? AND assignment_source = 'auto';",
                        (mid,),
                    )
                    if face_db_rows:
                        conn.executemany(
                            """
                            INSERT INTO face_detections (
                                id, media_id, bbox_x, bbox_y, bbox_w, bbox_h,
                                det_confidence, quality_score, embedding_ref,
                                assignment_source, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'auto', ?, ?);
                            """,
                            face_db_rows,
                        )
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET face_state = 'done', face_model_ver = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (self._face_analyzer.model_version, now, mid),
                    )

                stats.faces_photos_processed += 1
                stats.faces_detected += len(detected)

                # Flush encrypted biometric batch periodically for crash safety
                if len(pending_biometrics) >= 25:
                    self._biometric_store.put_many(pending_biometrics)  # type: ignore[arg-type]
                    pending_biometrics.clear()
            except Exception as exc:
                stats.errors_count += 1
                stats.recent_errors.append(f"{row['file_name']}: {exc}")
                if len(stats.recent_errors) > 30:
                    stats.recent_errors.pop(0)
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET face_state = 'failed', last_error = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (str(exc), now, mid),
                    )
            finally:
                stats.processed += 1
                if stats.processed % 5 == 0 or stats.processed == stats.total_pending:
                    publish("ai.progress", stats, None)
                cur_profile = self._get_settings().resource_profile
                if cur_profile == "quiet":
                    time.sleep(0.10)
                elif cur_profile == "balanced":
                    time.sleep(0.02)

        if pending_biometrics:
            self._biometric_store.put_many(pending_biometrics)  # type: ignore[arg-type]
            pending_biometrics.clear()

        # Release VRAM before running CPU clustering
        self._face_analyzer.unload()
        stats.stage = "clustering"
        publish("ai.progress", stats, None)
        cluster_faces(self._db, self._biometric_store)

    def _run_videos_stage(
        self,
        stats: AiJobStats,
        publish: Callable[[str, AiJobStats, AiJobState | None], None],
    ) -> None:
        """Generate video sprites, extract scene keyframes, embed via SigLIP 2 & scan faces."""
        import numpy as np

        stats.stage = "videos"
        if not self._embedder.is_downloaded():
            publish("ai.downloading", stats, "downloading")
            self._embedder.ensure_downloaded()
            publish("ai.progress", stats, "running")

        with self._db.connection() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT m.id, m.file_name, m.duration_ms, m.video_sprite_relpath,
                           p.embed_state, p.embed_model_ver, p.face_state
                    FROM media_items m
                    JOIN media_pipeline_state p ON p.media_id = m.id
                    WHERE m.media_type = 'video'
                      AND m.is_live_companion = 0
                      AND m.availability = 'available'
                      AND (m.video_sprite_relpath IS NULL
                           OR p.embed_state IN ('pending', 'failed')
                           OR p.embed_model_ver IS NULL
                           OR p.embed_model_ver != ?)
                    ORDER BY m.captured_at_utc DESC;
                    """,
                    (self._embedder.model_version,),
                ).fetchall()
            ]

        stats.total_pending = len(rows)
        stats.processed = 0
        publish("ai.progress", stats, "running")
        if not rows:
            return

        self._video_previews_dir.mkdir(parents=True, exist_ok=True)
        keyframes_for_faces: list[tuple[str, list[Path]]] = []

        # Phase A: Storyboard sprite + Scene-change keyframe extraction + SigLIP 2 embedding
        for row in rows:
            if self._check_control(stats, publish):
                break

            mid = str(row["id"])
            ref = self._repository.get_media_file_ref(mid)
            video_path = self._repository.resolve_original_path(ref) if ref is not None else None
            now = _utc_now()
            if video_path is None or not video_path.is_file():
                stats.processed += 1
                continue

            dur_ms = int(row["duration_ms"]) if row["duration_ms"] is not None else None
            try:
                sprite_rel = str(row["video_sprite_relpath"]) if row["video_sprite_relpath"] else ""
                if not sprite_rel or not (self._video_previews_dir / sprite_rel).is_file():
                    sprite = generate_video_sprite(
                        media_id=mid,
                        video_path=video_path,
                        duration_ms=dur_ms,
                        video_previews_dir=self._video_previews_dir,
                    )
                    if sprite is not None:
                        with self._db.transaction() as conn:
                            conn.execute(
                                """
                                UPDATE media_items
                                SET video_sprite_relpath = ?, video_sprite_frames = ?,
                                    updated_at = ?
                                WHERE id = ?;
                                """,
                                (sprite.relpath, sprite.frame_count, now, mid),
                            )
                        stats.video_sprites_generated += 1

                kfs = extract_video_keyframes(
                    media_id=mid,
                    video_path=video_path,
                    duration_ms=dur_ms,
                    video_previews_dir=self._video_previews_dir,
                )
                if kfs:
                    vectors = self._embedder.embed_images([kf.abs_path for kf in kfs])
                    stats.provider_used = self._embedder.vision_provider_used
                    payload = [
                        (kf.timestamp_ms, kf.relpath, vec)
                        for kf, vec in zip(kfs, vectors, strict=True)
                    ]
                    self._video_vector_store.upsert_video_keyframes(
                        mid,
                        payload,
                        model_ver=self._embedder.model_version,
                    )
                    stats.video_keyframes_indexed += len(kfs)
                    keyframes_for_faces.append((mid, [kf.abs_path for kf in kfs]))
                else:
                    with self._db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE media_pipeline_state
                            SET embed_state = 'done', embed_model_ver = ?, updated_at = ?
                            WHERE media_id = ?;
                            """,
                            (self._embedder.model_version, now, mid),
                        )

                stats.videos_processed += 1
            except Exception as exc:
                stats.errors_count += 1
                stats.recent_errors.append(f"{row['file_name']}: {exc}")
                if len(stats.recent_errors) > 30:
                    stats.recent_errors.pop(0)
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET embed_state = 'failed', last_error = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (str(exc), now, mid),
                    )
            finally:
                stats.processed += 1
                publish("ai.progress", stats, None)
                cur_profile = self._get_settings().resource_profile
                if cur_profile == "quiet":
                    time.sleep(0.10)
                elif cur_profile == "balanced":
                    time.sleep(0.02)

        # Strictly release SigLIP 2 VRAM before optional keyframe face scanning
        self._embedder.unload_vision()

        # Phase B: Optional face detection over sampled video keyframes (deduplicated per video)
        if (
            not self._cancel_event.is_set()
            and self._get_settings().biometrics_enabled
            and keyframes_for_faces
            and self._face_analyzer.is_downloaded()
        ):
            stats.stage = "video_faces"
            publish("ai.progress", stats, None)
            self._face_crops_dir.mkdir(parents=True, exist_ok=True)
            pending_bio: dict[str, object] = {}

            for mid, kf_paths in keyframes_for_faces:
                if self._check_control(stats, publish):
                    break
                now = _utc_now()
                # Keep clearest non-duplicate faces within the same video (cosine <= 0.72)
                kept_faces: list[object] = []
                kept_embs: list[np.ndarray] = []
                for kf_path in kf_paths:
                    try:
                        found = self._face_analyzer.analyze_image(kf_path)
                    except Exception:
                        continue
                    for face in found:
                        if any(float(np.dot(face.embedding, prev)) > 0.72 for prev in kept_embs):
                            continue
                        kept_faces.append(face)
                        kept_embs.append(face.embedding)

                face_db_rows: list[tuple[object, ...]] = []
                for face in kept_faces:
                    face_id = str(uuid.uuid4())
                    pending_bio[face_id] = face.embedding  # type: ignore[attr-defined]
                    crop_path = self._face_crops_dir / f"{face_id}.webp"
                    tmp_crop = crop_path.with_suffix(".webp.tmp")
                    face.crop_image.save(  # type: ignore[attr-defined]
                        tmp_crop, format="WEBP", quality=82, method=4
                    )
                    tmp_crop.replace(crop_path)
                    face_db_rows.append(
                        (
                            face_id,
                            mid,
                            face.bbox_x,  # type: ignore[attr-defined]
                            face.bbox_y,  # type: ignore[attr-defined]
                            face.bbox_w,  # type: ignore[attr-defined]
                            face.bbox_h,  # type: ignore[attr-defined]
                            face.det_confidence,  # type: ignore[attr-defined]
                            face.quality_score,  # type: ignore[attr-defined]
                            face_id,
                            now,
                            now,
                        )
                    )

                with self._db.transaction() as conn:
                    conn.execute(
                        "DELETE FROM face_detections "
                        "WHERE media_id = ? AND assignment_source = 'auto';",
                        (mid,),
                    )
                    if face_db_rows:
                        conn.executemany(
                            """
                            INSERT INTO face_detections (
                                id, media_id, bbox_x, bbox_y, bbox_w, bbox_h,
                                det_confidence, quality_score, embedding_ref,
                                assignment_source, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'auto', ?, ?);
                            """,
                            face_db_rows,
                        )
                    conn.execute(
                        """
                        UPDATE media_pipeline_state
                        SET face_state = 'done', face_model_ver = ?, updated_at = ?
                        WHERE media_id = ?;
                        """,
                        (self._face_analyzer.model_version, now, mid),
                    )
                stats.faces_detected += len(kept_faces)

            if pending_bio:
                self._biometric_store.put_many(pending_bio)  # type: ignore[arg-type]
                self._face_analyzer.unload()
                cluster_faces(self._db, self._biometric_store)

    async def pause(self) -> AiJobSnapshot:
        if self.is_active and not self._pause_event.is_set():
            self._pause_event.set()
            if self._eta is not None:
                paused_snap = self._eta.pause()
                self._snapshot.stats.update(paused_snap.to_dict())
            self._snapshot.state = "paused"
            await self._event_hub.publish("ai.paused", self._snapshot.to_dict())
        return self._snapshot

    async def resume(self) -> AiJobSnapshot:
        if self.is_active and self._pause_event.is_set():
            self._pause_event.clear()
            if self._eta is not None:
                self._eta.resume()
            self._snapshot.state = "running"
            await self._event_hub.publish("ai.resumed", self._snapshot.to_dict())
        return self._snapshot

    async def cancel(self) -> AiJobSnapshot:
        if self.is_active:
            self._cancel_event.set()
            self._pause_event.clear()
            self._snapshot.state = "cancelling"
            await self._event_hub.publish("ai.cancelling", self._snapshot.to_dict())
        return self._snapshot

    async def shutdown(self) -> None:
        if self._task is not None and not self._task.done():
            self._cancel_event.set()
            self._pause_event.clear()
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except TimeoutError:
                self._task.cancel()
        self._embedder.unload_all()
        self._ocr_engine.unload()
        self._face_analyzer.unload()
