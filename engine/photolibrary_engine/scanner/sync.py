"""Two-stage fast sync engine with move/rename reconciliation and resumable batching."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..db.connection import DatabaseManager
from ..media.geocoder import format_geo_text, reverse_geocode_coords
from ..media.metadata import extract_metadata
from ..media.motion_photo import detect_embedded_motion_photo
from ..media.thumbnailer import generate_thumbnails
from ..media.tools import find_tool
from .formats import IGNORED_DIR_NAMES, classify_media_type
from .hashing import compute_fast_hash, compute_sha256
from .volumes import resolve_source_location


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class SyncErrorItem:
    source_name: str
    relative_path: str
    error: str
    ts: str = field(default_factory=_utc_now)


@dataclass
class SyncStats:
    stage: str = "idle"
    sources_total: int = 0
    sources_completed: int = 0
    sources_offline: int = 0
    current_source: str | None = None
    files_discovered: int = 0
    files_processed: int = 0
    stage_total: int = 0
    stage_processed: int = 0
    unchanged: int = 0
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    thumbnails_generated: int = 0
    errors_count: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    items_per_second: float | None = None
    estimated_finish_at: str | None = None
    recent_errors: list[SyncErrorItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "stage": self.stage,
            "sources_total": self.sources_total,
            "sources_completed": self.sources_completed,
            "sources_offline": self.sources_offline,
            "current_source": self.current_source,
            "files_discovered": self.files_discovered,
            "files_processed": self.files_processed,
            "stage_total": self.stage_total,
            "stage_processed": self.stage_processed,
            "unchanged": self.unchanged,
            "added": self.added,
            "updated": self.updated,
            "moved": self.moved,
            "missing": self.missing,
            "thumbnails_generated": self.thumbnails_generated,
            "errors_count": self.errors_count,
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self.eta_seconds,
            "items_per_second": self.items_per_second,
            "estimated_finish_at": self.estimated_finish_at,
            "recent_errors": [
                {
                    "source_name": e.source_name,
                    "relative_path": e.relative_path,
                    "error": e.error,
                    "ts": e.ts,
                }
                for e in self.recent_errors
            ],
        }


@dataclass(frozen=True)
class _DiscoveredFile:
    abs_path: Path
    relative_path: str
    file_name: str
    extension: str
    media_type: str
    size_bytes: int
    mtime_ns: int


@dataclass(frozen=True)
class _ExistingRow:
    id: str
    source_id: str
    relative_path: str
    size_bytes: int
    mtime_ns: int
    fast_hash: str | None
    content_hash: str | None
    availability: str
    thumb_state: str


class SyncEngine:
    """Safely scans registered read-only sources into the unified SQLite catalog."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        thumbnails_dir: Path,
        pause_event: threading.Event | None = None,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[SyncStats], None] | None = None,
    ) -> None:
        self._db = db
        self._thumbnails_dir = thumbnails_dir
        self._pause_event = pause_event or threading.Event()
        self._cancel_event = cancel_event or threading.Event()
        self._on_progress = on_progress
        self._last_emit = 0.0

    def _check_control(self) -> bool:
        """Wait while paused; return True if cancelled."""
        while self._pause_event.is_set():
            if self._cancel_event.is_set():
                return True
            time.sleep(0.1)
        return self._cancel_event.is_set()

    def _emit(self, stats: SyncStats, *, force: bool = False) -> None:
        if self._on_progress is None:
            return
        now = time.monotonic()
        if force or (now - self._last_emit) >= 0.2:
            self._last_emit = now
            self._on_progress(stats)

    def _record_error(self, stats: SyncStats, source_name: str, rel_path: str, exc: object) -> None:
        stats.errors_count += 1
        stats.recent_errors.append(
            SyncErrorItem(source_name=source_name, relative_path=rel_path, error=str(exc))
        )
        if len(stats.recent_errors) > 50:
            stats.recent_errors.pop(0)

    def sync_sources(self, source_id: str | None = None) -> SyncStats:
        """Synchronize all registered sources or a single source by ID."""
        with self._db.connection() as conn:
            if source_id:
                rows = conn.execute(
                    "SELECT * FROM sources WHERE id = ?;", (source_id,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sources ORDER BY name COLLATE NOCASE ASC;"
                ).fetchall()
            sources = [dict(row) for row in rows]

        stats = SyncStats(sources_total=len(sources))
        self._emit(stats, force=True)

        for src in sources:
            if self._check_control():
                break
            self._sync_single_source(src, stats)
            stats.sources_completed += 1
            self._emit(stats, force=True)

        stats.stage = "completed"
        stats.current_source = None
        self._emit(stats, force=True)
        return stats

    def _sync_single_source(self, source: dict[str, object], stats: SyncStats) -> None:
        src_id = str(source["id"])
        src_name = str(source["name"])
        root_path = str(source["root_path"])
        volume_guid = source.get("volume_guid")
        volume_guid_str = str(volume_guid) if volume_guid else None

        stats.current_source = src_name
        self._emit(stats, force=True)

        resolved_path, status, new_guid, new_label = resolve_source_location(
            root_path, volume_guid_str
        )
        now = _utc_now()

        if resolved_path is None or status == "offline":
            stats.sources_offline += 1
            with self._db.transaction() as conn:
                conn.execute(
                    "UPDATE sources SET status = 'offline', updated_at = ? WHERE id = ?;",
                    (now, src_id),
                )
                conn.execute(
                    """
                    UPDATE media_items
                    SET availability = 'offline', updated_at = ?
                    WHERE source_id = ? AND availability = 'available';
                    """,
                    (now, src_id),
                )
            return

        # Online (possibly remapped to a new Windows drive letter via Volume GUID)
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE sources
                SET root_path = ?,
                    volume_guid = COALESCE(?, volume_guid),
                    volume_label = COALESCE(?, volume_label),
                    status = 'scanning',
                    last_scan_started_at = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (str(resolved_path), new_guid, new_label, now, now, src_id),
            )

        existing_by_path = self._load_source_existing(src_id)
        stats.stage = "discovering"
        self._emit(stats, force=True)
        discovered = self._discover_files(resolved_path, stats, src_name)
        if self._check_control():
            self._mark_source_online(src_id, completed=False)
            return

        seen_paths: set[str] = set()
        to_process: list[_DiscoveredFile] = []
        reactivate_ids: list[str] = []
        resume_thumbs: list[tuple[str, _DiscoveredFile]] = []

        # Stage 1: Fast stat-only pass (skips unchanged files without reading bytes)
        stats.stage = "scanning"
        has_ffmpeg = find_tool("ffmpeg") is not None
        for item in discovered:
            seen_paths.add(item.relative_path)
            existing = existing_by_path.get(item.relative_path)
            if (
                existing is not None
                and existing.size_bytes == item.size_bytes
                and existing.mtime_ns == item.mtime_ns
            ):
                stats.unchanged += 1
                stats.files_processed += 1
                if existing.availability != "available":
                    reactivate_ids.append(existing.id)
                if existing.thumb_state == "pending" or (
                    existing.thumb_state == "skipped" and item.media_type == "video" and has_ffmpeg
                ):
                    resume_thumbs.append((existing.id, item))
            else:
                to_process.append(item)

        if reactivate_ids:
            with self._db.transaction() as conn:
                ts = _utc_now()
                conn.executemany(
                    """
                    UPDATE media_items
                    SET availability = 'available', updated_at = ?
                    WHERE id = ?;
                    """,
                    [(ts, mid) for mid in reactivate_ids],
                )

        self._emit(stats, force=True)

        # Unseen rows in this source (plus any previously missing rows across library)
        # are candidates for move/rename reconciliation.
        unseen_in_source = [
            row
            for rel, row in existing_by_path.items()
            if rel not in seen_paths and row.availability in ("available", "offline")
        ]
        missing_pool = self._build_missing_reconcile_pool(unseen_in_source)
        reconciled_ids: set[str] = set()

        # Stage 2: Process changed, moved, or newly added files
        stats.stage = "processing"
        stats.stage_total = len(to_process) + len(resume_thumbs)
        stats.stage_processed = 0
        self._emit(stats, force=True)

        for item in to_process:
            if self._check_control():
                self._mark_source_online(src_id, completed=False)
                return

            try:
                self._process_single_file(
                    src_id=src_id,
                    src_name=src_name,
                    item=item,
                    existing_at_path=existing_by_path.get(item.relative_path),
                    missing_pool=missing_pool,
                    reconciled_ids=reconciled_ids,
                    stats=stats,
                )
            except Exception as exc:
                self._record_error(stats, src_name, item.relative_path, exc)
            finally:
                stats.files_processed += 1
                stats.stage_processed += 1
                self._emit(stats)

        # Resume any pending thumbnails left over from an earlier interrupted sync
        for media_id, item in resume_thumbs:
            if self._check_control():
                self._mark_source_online(src_id, completed=False)
                return
            self._generate_and_store_thumbnail(media_id, item, stats)
            stats.stage_processed += 1
            self._emit(stats)

        # Mark truly disappeared files as 'missing' (never auto-deleted)
        missing_ids = [row.id for row in unseen_in_source if row.id not in reconciled_ids]
        if missing_ids:
            ts = _utc_now()
            with self._db.transaction() as conn:
                conn.executemany(
                    "UPDATE media_items SET availability = 'missing', updated_at = ? WHERE id = ?;",
                    [(ts, mid) for mid in missing_ids],
                )
            stats.missing += len(missing_ids)

        # Pair companion Live Photos, backfill Android Motion Photos & offline geo
        stats.stage = "finalizing"
        self._emit(stats, force=True)
        self._pair_live_photos(src_id)
        # Detect embedded Android/Samsung Motion Photos on any newly migrated photos once
        self._backfill_android_motion_photos(src_id, resolved_path)
        # Backfill offline reverse geocoding for existing GPS media missing geo names
        self._backfill_offline_geo(src_id)
        self._mark_source_online(src_id, completed=True)

    def _mark_source_online(self, src_id: str, *, completed: bool) -> None:
        ts = _utc_now()
        with self._db.transaction() as conn:
            if completed:
                conn.execute(
                    """
                    UPDATE sources
                    SET status = 'online', last_scan_completed_at = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (ts, ts, src_id),
                )
            else:
                conn.execute(
                    "UPDATE sources SET status = 'online', updated_at = ? WHERE id = ?;",
                    (ts, src_id),
                )

    def _load_source_existing(self, src_id: str) -> dict[str, _ExistingRow]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.source_id, m.relative_path, m.size_bytes, m.mtime_ns,
                       m.fast_hash, m.content_hash, m.availability,
                       COALESCE(p.thumb_state, 'pending') AS thumb_state
                FROM media_items m
                LEFT JOIN media_pipeline_state p ON p.media_id = m.id
                WHERE m.source_id = ?;
                """,
                (src_id,),
            ).fetchall()
        return {str(row["relative_path"]): _ExistingRow(**dict(row)) for row in rows}

    def _build_missing_reconcile_pool(
        self,
        unseen_in_source: list[_ExistingRow],
    ) -> dict[tuple[int, str], list[_ExistingRow]]:
        pool: dict[tuple[int, str], list[_ExistingRow]] = {}
        seen_ids: set[str] = set()

        def _add(row: _ExistingRow) -> None:
            if row.id in seen_ids or not row.fast_hash:
                return
            seen_ids.add(row.id)
            pool.setdefault((row.size_bytes, row.fast_hash), []).append(row)

        for row in unseen_in_source:
            _add(row)

        with self._db.connection() as conn:
            missing_rows = conn.execute(
                """
                SELECT m.id, m.source_id, m.relative_path, m.size_bytes, m.mtime_ns,
                       m.fast_hash, m.content_hash, m.availability,
                       COALESCE(p.thumb_state, 'done') AS thumb_state
                FROM media_items m
                LEFT JOIN media_pipeline_state p ON p.media_id = m.id
                WHERE m.availability = 'missing' AND m.fast_hash IS NOT NULL;
                """
            ).fetchall()
        for row in missing_rows:
            _add(_ExistingRow(**dict(row)))

        return pool

    def _discover_files(
        self,
        root_path: Path,
        stats: SyncStats,
        src_name: str,
    ) -> list[_DiscoveredFile]:
        discovered: list[_DiscoveredFile] = []
        root_str = str(root_path)

        for dirpath, dirnames, filenames in os.walk(root_str):
            if self._check_control():
                break

            # Prune system/hidden directories in-place
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and d.lower() not in IGNORED_DIR_NAMES
            ]

            for filename in filenames:
                if filename.startswith("."):
                    continue
                ext = Path(filename).suffix.lower()
                media_type = classify_media_type(ext)
                if media_type is None:
                    continue

                abs_path = Path(dirpath) / filename
                try:
                    st = abs_path.stat()
                except OSError as exc:
                    self._record_error(stats, src_name, filename, exc)
                    continue

                rel_posix = abs_path.relative_to(root_path).as_posix()
                discovered.append(
                    _DiscoveredFile(
                        abs_path=abs_path,
                        relative_path=rel_posix,
                        file_name=filename,
                        extension=ext,
                        media_type=media_type,
                        size_bytes=st.st_size,
                        mtime_ns=st.st_mtime_ns,
                    )
                )
                stats.files_discovered += 1
                if stats.files_discovered % 100 == 0:
                    self._emit(stats)

        return discovered

    def _process_single_file(
        self,
        *,
        src_id: str,
        src_name: str,
        item: _DiscoveredFile,
        existing_at_path: _ExistingRow | None,
        missing_pool: dict[tuple[int, str], list[_ExistingRow]],
        reconciled_ids: set[str],
        stats: SyncStats,
    ) -> None:
        fast_hash = compute_fast_hash(item.abs_path, size_bytes=item.size_bytes)

        # Case A: Reconcile moved or renamed file while preserving media_id & curation links
        if existing_at_path is None:
            candidates = missing_pool.get((item.size_bytes, fast_hash), [])
            matched_row: _ExistingRow | None = None
            content_hash: str | None = None
            for cand in candidates:
                if cand.id in reconciled_ids:
                    continue
                if content_hash is None:
                    content_hash = compute_sha256(item.abs_path)
                if cand.content_hash and cand.content_hash != content_hash:
                    continue
                matched_row = cand
                break

            if matched_row is not None:
                ts = _utc_now()
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE media_items
                        SET source_id = ?,
                            relative_path = ?,
                            file_name = ?,
                            extension = ?,
                            mtime_ns = ?,
                            content_hash = COALESCE(?, content_hash),
                            availability = 'available',
                            updated_at = ?
                        WHERE id = ?;
                        """,
                        (
                            src_id,
                            item.relative_path,
                            item.file_name,
                            item.extension,
                            item.mtime_ns,
                            content_hash,
                            ts,
                            matched_row.id,
                        ),
                    )
                    conn.execute(
                        "UPDATE media_fts SET file_name = ? WHERE media_id = ?;",
                        (item.file_name, matched_row.id),
                    )
                reconciled_ids.add(matched_row.id)
                stats.moved += 1
                return

        # Case B / C: New or modified file
        content_hash = compute_sha256(item.abs_path)
        meta = extract_metadata(item.abs_path, item.media_type, item.mtime_ns)
        geo = reverse_geocode_coords(meta.gps_lat, meta.gps_lon)
        geo_country = geo.country if geo else None
        geo_state = geo.state if geo else None
        geo_city = geo.city if geo else None
        geo_locality = geo.locality if geo else None
        geo_text = format_geo_text(geo_country, geo_state, geo_city, geo_locality)
        now = _utc_now()

        if existing_at_path is not None:
            media_id = existing_at_path.id
            thumb = generate_thumbnails(
                media_id=media_id,
                file_path=item.abs_path,
                media_type=item.media_type,
                thumbnails_dir=self._thumbnails_dir,
            )
            if thumb.status == "done":
                stats.thumbnails_generated += 1

            with self._db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE media_items
                    SET file_name = ?, extension = ?, media_type = ?,
                        size_bytes = ?, mtime_ns = ?, fast_hash = ?, content_hash = ?,
                        phash = COALESCE(?, phash),
                        width = ?, height = ?, orientation = ?, duration_ms = ?,
                        captured_at_utc = CASE
                            WHEN date_source = 'user_override' THEN captured_at_utc
                            ELSE ?
                        END,
                        captured_tz_offset = CASE
                            WHEN date_source = 'user_override' THEN captured_tz_offset
                            ELSE ?
                        END,
                        date_source = CASE
                            WHEN date_source = 'user_override' THEN date_source
                            ELSE ?
                        END,
                        gps_lat = ?, gps_lon = ?,
                        geo_country = COALESCE(geo_country, ?),
                        geo_state = COALESCE(geo_state, ?),
                        geo_city = COALESCE(geo_city, ?),
                        geo_locality = COALESCE(geo_locality, ?),
                        thumbhash = COALESCE(?, thumbhash),
                        thumb_sm_relpath = COALESCE(?, thumb_sm_relpath),
                        thumb_md_relpath = COALESCE(?, thumb_md_relpath),
                        blur_score = COALESCE(?, blur_score),
                        availability = 'available',
                        updated_at = ?
                    WHERE id = ?;
                    """,
                    (
                        item.file_name,
                        item.extension,
                        item.media_type,
                        item.size_bytes,
                        item.mtime_ns,
                        fast_hash,
                        content_hash,
                        thumb.phash,
                        meta.width,
                        meta.height,
                        meta.orientation,
                        meta.duration_ms,
                        meta.captured_at_utc,
                        meta.captured_tz_offset,
                        meta.date_source,
                        meta.gps_lat,
                        meta.gps_lon,
                        geo_country,
                        geo_state,
                        geo_city,
                        geo_locality,
                        thumb.placeholder_data_uri,
                        thumb.sm_relpath,
                        thumb.md_relpath,
                        thumb.blur_score,
                        now,
                        media_id,
                    ),
                )
                self._upsert_exif_and_pipeline(conn, media_id, meta, thumb, now)
                conn.execute(
                    """
                    UPDATE media_fts
                    SET file_name = ?,
                        geo_text = CASE WHEN geo_text = '' THEN ? ELSE geo_text END
                    WHERE media_id = ?;
                    """,
                    (item.file_name, geo_text, media_id),
                )
            stats.updated += 1
            return

        # Brand new media item
        media_id = str(uuid.uuid4())
        thumb = generate_thumbnails(
            media_id=media_id,
            file_path=item.abs_path,
            media_type=item.media_type,
            thumbnails_dir=self._thumbnails_dir,
        )
        if thumb.status == "done":
            stats.thumbnails_generated += 1

        motion_type: str | None = None
        motion_offset: int | None = None
        motion_length: int | None = None
        live_group_id: str | None = None
        if item.media_type == "photo":
            embedded = detect_embedded_motion_photo(item.abs_path)
            if embedded is not None:
                motion_type = "android_motion"
                motion_offset = embedded.offset_bytes
                motion_length = embedded.length_bytes
                live_group_id = media_id
            else:
                motion_type = "none"

        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO media_items (
                    id, source_id, relative_path, file_name, extension, media_type,
                    size_bytes, mtime_ns, fast_hash, content_hash, phash,
                    width, height, orientation, duration_ms,
                    captured_at_utc, captured_tz_offset, date_source,
                    gps_lat, gps_lon, geo_country, geo_state, geo_city, geo_locality,
                    thumbhash, thumb_sm_relpath, thumb_md_relpath, blur_score,
                    live_photo_group_id, motion_type, motion_offset_bytes, motion_length_bytes,
                    availability, created_at, updated_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    'available', ?, ?
                );
                """,
                (
                    media_id,
                    src_id,
                    item.relative_path,
                    item.file_name,
                    item.extension,
                    item.media_type,
                    item.size_bytes,
                    item.mtime_ns,
                    fast_hash,
                    content_hash,
                    thumb.phash,
                    meta.width,
                    meta.height,
                    meta.orientation,
                    meta.duration_ms,
                    meta.captured_at_utc,
                    meta.captured_tz_offset,
                    meta.date_source,
                    meta.gps_lat,
                    meta.gps_lon,
                    geo_country,
                    geo_state,
                    geo_city,
                    geo_locality,
                    thumb.placeholder_data_uri,
                    thumb.sm_relpath,
                    thumb.md_relpath,
                    thumb.blur_score,
                    live_group_id,
                    motion_type,
                    motion_offset,
                    motion_length,
                    now,
                    now,
                ),
            )
            self._upsert_exif_and_pipeline(conn, media_id, meta, thumb, now)
            conn.execute(
                """
                INSERT INTO media_fts (
                    media_id, file_name, user_caption, geo_text, people_text, album_text, ocr_text
                )
                VALUES (?, ?, '', ?, '', '', '');
                """,
                (media_id, item.file_name, geo_text),
            )
        stats.added += 1

    def _upsert_exif_and_pipeline(
        self,
        conn: sqlite3.Connection,
        media_id: str,
        meta,  # type: ignore[no-untyped-def]
        thumb,  # type: ignore[no-untyped-def]
        now: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO media_exif (
                media_id, camera_make, camera_model, lens_model,
                iso, aperture, shutter_speed, focal_length,
                video_codec, audio_codec, fps, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(media_id) DO UPDATE SET
                camera_make = excluded.camera_make,
                camera_model = excluded.camera_model,
                lens_model = excluded.lens_model,
                iso = excluded.iso,
                aperture = excluded.aperture,
                shutter_speed = excluded.shutter_speed,
                focal_length = excluded.focal_length,
                video_codec = excluded.video_codec,
                audio_codec = excluded.audio_codec,
                fps = excluded.fps,
                raw_json = excluded.raw_json;
            """,
            (
                media_id,
                meta.camera_make,
                meta.camera_model,
                meta.lens_model,
                meta.iso,
                meta.aperture,
                meta.shutter_speed,
                meta.focal_length,
                meta.video_codec,
                meta.audio_codec,
                meta.fps,
                json.dumps(meta.raw_exif) if meta.raw_exif else None,
            ),
        )
        phash_state = "done" if thumb.phash else "skipped"
        conn.execute(
            """
            INSERT INTO media_pipeline_state (
                media_id, metadata_state, thumb_state, phash_state, last_error, updated_at
            )
            VALUES (?, 'done', ?, ?, ?, ?)
            ON CONFLICT(media_id) DO UPDATE SET
                metadata_state = 'done',
                thumb_state = excluded.thumb_state,
                phash_state = excluded.phash_state,
                last_error = excluded.last_error,
                updated_at = excluded.updated_at;
            """,
            (media_id, thumb.status, phash_state, thumb.error, now),
        )

    def _generate_and_store_thumbnail(
        self,
        media_id: str,
        item: _DiscoveredFile,
        stats: SyncStats,
    ) -> None:
        thumb = generate_thumbnails(
            media_id=media_id,
            file_path=item.abs_path,
            media_type=item.media_type,
            thumbnails_dir=self._thumbnails_dir,
        )
        now = _utc_now()
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE media_items
                SET thumbhash = COALESCE(?, thumbhash),
                    thumb_sm_relpath = COALESCE(?, thumb_sm_relpath),
                    thumb_md_relpath = COALESCE(?, thumb_md_relpath),
                    blur_score = COALESCE(?, blur_score),
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    thumb.placeholder_data_uri,
                    thumb.sm_relpath,
                    thumb.md_relpath,
                    thumb.blur_score,
                    now,
                    media_id,
                ),
            )
            conn.execute(
                """
                UPDATE media_pipeline_state
                SET thumb_state = ?, last_error = ?, updated_at = ?
                WHERE media_id = ?;
                """,
                (thumb.status, thumb.error, now, media_id),
            )
        if thumb.status == "done":
            stats.thumbnails_generated += 1

    def _pair_live_photos(self, src_id: str) -> None:
        """Link Apple Live Photo still + short <=10s .mov sharing identical folder & stem."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, relative_path, extension, media_type, duration_ms,
                       live_photo_group_id, motion_type, is_live_companion
                FROM media_items
                WHERE source_id = ? AND availability = 'available';
                """,
                (src_id,),
            ).fetchall()

        by_stem: dict[str, list[dict[str, object]]] = {}
        for row in rows:
            rel = str(row["relative_path"])
            stem_key = str(Path(rel).with_suffix("")).lower()
            by_stem.setdefault(stem_key, []).append(dict(row))

        photo_updates: list[tuple[str, str]] = []
        mov_updates: list[tuple[str, str]] = []
        for group in by_stem.values():
            if len(group) < 2:
                continue
            photos = [g for g in group if g["media_type"] == "photo"]
            movs = [
                g
                for g in group
                if str(g["extension"]).lower() == ".mov"
                and (g["duration_ms"] is None or int(g["duration_ms"]) <= 10_000)
            ]
            if len(photos) == 1 and len(movs) == 1:
                existing_gid = photos[0]["live_photo_group_id"] or movs[0]["live_photo_group_id"]
                gid = str(existing_gid) if existing_gid else str(uuid.uuid4())
                if (
                    photos[0]["live_photo_group_id"] != gid
                    or photos[0]["motion_type"] != "apple_live"
                    or int(photos[0]["is_live_companion"] or 0) != 0
                ):
                    photo_updates.append((gid, str(photos[0]["id"])))
                if (
                    movs[0]["live_photo_group_id"] != gid
                    or movs[0]["motion_type"] != "apple_live"
                    or int(movs[0]["is_live_companion"] or 0) != 1
                ):
                    mov_updates.append((gid, str(movs[0]["id"])))

        if photo_updates or mov_updates:
            with self._db.transaction() as conn:
                if photo_updates:
                    conn.executemany(
                        """
                        UPDATE media_items
                        SET live_photo_group_id = ?, motion_type = 'apple_live',
                            is_live_companion = 0
                        WHERE id = ?;
                        """,
                        photo_updates,
                    )
                if mov_updates:
                    conn.executemany(
                        """
                        UPDATE media_items
                        SET live_photo_group_id = ?, motion_type = 'apple_live',
                            is_live_companion = 1
                        WHERE id = ?;
                        """,
                        mov_updates,
                    )

    def _backfill_android_motion_photos(self, src_id: str, effective_root: Path) -> None:
        """Scan previously indexed photos once for embedded Android/Samsung Motion MP4s."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, relative_path
                FROM media_items
                WHERE source_id = ?
                  AND media_type = 'photo'
                  AND availability = 'available'
                  AND motion_type IS NULL;
                """,
                (src_id,),
            ).fetchall()

        if not rows:
            return

        now = _utc_now()
        motion_updates: list[tuple[str, int, int, str, str]] = []
        static_ids: list[tuple[str, str]] = []
        for row in rows:
            mid = str(row["id"])
            abs_path = effective_root / Path(str(row["relative_path"]))
            embedded = detect_embedded_motion_photo(abs_path)
            if embedded is not None:
                motion_updates.append(
                    (mid, embedded.offset_bytes, embedded.length_bytes, now, mid)
                )
            else:
                static_ids.append((now, mid))

        with self._db.transaction() as conn:
            if motion_updates:
                conn.executemany(
                    """
                    UPDATE media_items
                    SET live_photo_group_id = COALESCE(live_photo_group_id, ?),
                        motion_type = 'android_motion',
                        motion_offset_bytes = ?,
                        motion_length_bytes = ?,
                        updated_at = ?
                    WHERE id = ?;
                    """,
                    motion_updates,
                )
            if static_ids:
                conn.executemany(
                    "UPDATE media_items SET motion_type = 'none', updated_at = ? WHERE id = ?;",
                    static_ids,
                )

    def _backfill_offline_geo(self, src_id: str) -> None:
        """Populate offline Country/State/City for GPS items indexed before M2."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, gps_lat, gps_lon
                FROM media_items
                WHERE source_id = ?
                  AND gps_lat IS NOT NULL
                  AND gps_lon IS NOT NULL
                  AND geo_country IS NULL;
                """,
                (src_id,),
            ).fetchall()

        if not rows:
            return

        now = _utc_now()
        media_updates: list[tuple[str | None, str | None, str | None, str | None, str, str]] = []
        fts_updates: list[tuple[str, str]] = []
        for row in rows:
            geo = reverse_geocode_coords(float(row["gps_lat"]), float(row["gps_lon"]))
            if geo is None:
                continue
            mid = str(row["id"])
            media_updates.append((geo.country, geo.state, geo.city, geo.locality, now, mid))
            fts_updates.append(
                (format_geo_text(geo.country, geo.state, geo.city, geo.locality), mid)
            )

        if media_updates:
            with self._db.transaction() as conn:
                conn.executemany(
                    """
                    UPDATE media_items
                    SET geo_country = ?, geo_state = ?, geo_city = ?, geo_locality = ?,
                        updated_at = ?
                    WHERE id = ?;
                    """,
                    media_updates,
                )
                conn.executemany(
                    "UPDATE media_fts SET geo_text = ? WHERE media_id = ?;",
                    fts_updates,
                )
