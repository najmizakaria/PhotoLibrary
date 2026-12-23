"""SQLite catalog queries for sources, gallery, albums, facets, metadata fixes, & duplicates."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..ai.biometric_store import BiometricStore
from ..ai.face_clustering import refresh_people_fts_for_media
from ..media.geocoder import format_geo_text
from .connection import DatabaseManager
from .migrations import get_schema_version


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _sanitize_fts_query(raw: str) -> str | None:
    tokens = re.findall(r"[0-9A-Za-z_]+", raw.strip())
    if not tokens:
        return None
    return " AND ".join(f"{tok}*" for tok in tokens)


@dataclass(frozen=True)
class CatalogStats:
    schema_version: int
    journal_mode: str
    sources_count: int
    media_count: int
    albums_count: int
    people_count: int


@dataclass(frozen=True)
class SourceRecord:
    id: str
    name: str
    source_type: str
    volume_guid: str | None
    volume_label: str | None
    root_path: str
    status: str
    last_scan_started_at: str | None
    last_scan_completed_at: str | None
    created_at: str
    updated_at: str
    media_count: int = 0


@dataclass(frozen=True)
class SourceUnregisterCleanup:
    source_id: str
    source_name: str
    media_ids: list[str]
    thumb_relpaths: list[str]
    preview_relpaths: list[str]
    photo_vector_keys: list[int]
    video_vector_keys: list[int]
    face_ids: list[str]
    face_embedding_refs: list[str]


@dataclass(frozen=True)
class MediaGridItem:
    id: str
    source_id: str
    source_name: str
    source_status: str
    relative_path: str
    file_name: str
    extension: str
    media_type: str
    size_bytes: int
    width: int | None
    height: int | None
    duration_ms: int | None
    captured_at_utc: str | None
    date_source: str
    geo_country: str | None
    geo_state: str | None
    geo_city: str | None
    thumbhash: str | None
    has_thumb_sm: bool
    has_thumb_md: bool
    is_favorite: bool
    is_hidden: bool
    availability: str
    live_photo_group_id: str | None
    motion_type: str | None = None
    has_motion_video: bool = False
    has_video_sprite: bool = False
    video_sprite_frames: int | None = None


@dataclass(frozen=True)
class FaceDetectionRecord:
    id: str
    media_id: str
    person_id: str | None
    person_name: str | None
    person_is_self: bool
    bbox_x: float
    bbox_y: float
    bbox_w: float
    bbox_h: float
    det_confidence: float
    quality_score: float | None
    assignment_source: str
    file_name: str | None = None
    captured_at_utc: str | None = None


@dataclass(frozen=True)
class PersonRecord:
    id: str
    display_name: str | None
    is_self: bool
    is_hidden: bool
    cover_face_id: str | None
    face_count: int
    photo_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MediaDetailRecord:
    item: MediaGridItem
    captured_tz_offset: str | None
    orientation: int
    gps_lat: float | None
    gps_lon: float | None
    geo_locality: str | None
    user_caption: str | None
    blur_score: float | None
    camera_make: str | None
    camera_model: str | None
    lens_model: str | None
    iso: int | None
    aperture: float | None
    shutter_speed: str | None
    focal_length: float | None
    video_codec: str | None
    audio_codec: str | None
    fps: float | None
    thumb_state: str
    last_error: str | None
    album_ids: list[str] = field(default_factory=list)
    faces: list[FaceDetectionRecord] = field(default_factory=list)


@dataclass(frozen=True)
class MediaFileRef:
    id: str
    source_id: str
    source_root_path: str
    source_volume_guid: str | None
    relative_path: str
    file_name: str
    media_type: str
    availability: str
    thumb_sm_relpath: str | None
    thumb_md_relpath: str | None
    duration_ms: int | None = None
    video_sprite_relpath: str | None = None
    video_sprite_frames: int | None = None
    live_photo_group_id: str | None = None
    motion_type: str | None = None
    motion_offset_bytes: int | None = None
    motion_length_bytes: int | None = None
    motion_video_relpath: str | None = None


@dataclass(frozen=True)
class MemoryRecord:
    id: str
    memory_type: str
    title: str
    subtitle: str | None
    start_date: str | None
    end_date: str | None
    cover_media_id: str | None
    is_user_edited: bool
    is_dismissed: bool
    item_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MemoryDetailRecord:
    memory: MemoryRecord
    items: list[MediaGridItem]


@dataclass(frozen=True)
class TimelineBucket:
    year_month: str
    count: int


@dataclass(frozen=True)
class AlbumRecord:
    id: str
    title: str
    description: str | None
    album_type: str
    smart_filter: dict[str, Any] | None
    cover_media_id: str | None
    item_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class FacetCount:
    value: str
    label: str
    count: int


@dataclass(frozen=True)
class LibraryFacets:
    states: list[FacetCount]
    countries: list[FacetCount]
    cameras: list[FacetCount]
    favorites_count: int
    hidden_count: int
    open_duplicates_count: int


@dataclass(frozen=True)
class DuplicateMemberRecord:
    media: MediaGridItem
    similarity_score: float
    is_recommended_keep: bool
    blur_score: float | None


@dataclass(frozen=True)
class DuplicateGroupRecord:
    id: str
    match_type: str
    status: str
    created_at: str
    updated_at: str
    items: list[DuplicateMemberRecord]


def _row_to_grid_item(row: sqlite3.Row) -> MediaGridItem:
    keys = set(row.keys())
    raw_motion = str(row["motion_type"]) if "motion_type" in keys and row["motion_type"] else None
    motion_type = raw_motion if raw_motion in ("apple_live", "android_motion") else None
    return MediaGridItem(
        id=str(row["id"]),
        source_id=str(row["source_id"]),
        source_name=str(row["source_name"]),
        source_status=str(row["source_status"]),
        relative_path=str(row["relative_path"]),
        file_name=str(row["file_name"]),
        extension=str(row["extension"]),
        media_type=str(row["media_type"]),
        size_bytes=int(row["size_bytes"]),
        width=int(row["width"]) if row["width"] is not None else None,
        height=int(row["height"]) if row["height"] is not None else None,
        duration_ms=int(row["duration_ms"]) if row["duration_ms"] is not None else None,
        captured_at_utc=str(row["captured_at_utc"]) if row["captured_at_utc"] else None,
        date_source=str(row["date_source"]),
        geo_country=str(row["geo_country"]) if row["geo_country"] else None,
        geo_state=str(row["geo_state"]) if row["geo_state"] else None,
        geo_city=str(row["geo_city"]) if row["geo_city"] else None,
        thumbhash=str(row["thumbhash"]) if row["thumbhash"] else None,
        has_thumb_sm=bool(row["has_thumb_sm"]),
        has_thumb_md=bool(row["has_thumb_md"]),
        is_favorite=bool(row["is_favorite"]),
        is_hidden=bool(row["is_hidden"]),
        availability=str(row["availability"]),
        live_photo_group_id=(
            str(row["live_photo_group_id"]) if row["live_photo_group_id"] else None
        ),
        motion_type=motion_type,
        has_motion_video=motion_type is not None,
        has_video_sprite=bool(row["has_video_sprite"]) if "has_video_sprite" in keys else False,
        video_sprite_frames=(
            int(row["video_sprite_frames"])
            if "video_sprite_frames" in keys and row["video_sprite_frames"] is not None
            else None
        ),
    )


def _apply_smart_filter_clauses(
    smart_filter: dict[str, Any],
    where_clauses: list[str],
    joins: list[str],
    params: list[object],
) -> None:
    """Translate a saved smart-album JSON filter into safe parameterized SQL."""
    if smart_filter.get("favorites_only"):
        where_clauses.append("m.is_favorite = 1")
    if smart_filter.get("source_id"):
        where_clauses.append("m.source_id = ?")
        params.append(str(smart_filter["source_id"]))
    media_type = smart_filter.get("media_type")
    if media_type in ("photo", "video"):
        where_clauses.append("m.media_type = ?")
        params.append(media_type)
    if smart_filter.get("geo_country"):
        where_clauses.append("LOWER(COALESCE(m.geo_country, '')) = LOWER(?)")
        params.append(str(smart_filter["geo_country"]))
    if smart_filter.get("geo_state"):
        where_clauses.append("LOWER(COALESCE(m.geo_state, '')) = LOWER(?)")
        params.append(str(smart_filter["geo_state"]))
    if smart_filter.get("geo_city"):
        where_clauses.append("LOWER(COALESCE(m.geo_city, '')) = LOWER(?)")
        params.append(str(smart_filter["geo_city"]))
    if smart_filter.get("year"):
        where_clauses.append("substr(m.captured_at_utc, 1, 4) = ?")
        params.append(str(smart_filter["year"]))
    if smart_filter.get("camera"):
        if "LEFT JOIN media_exif e ON e.media_id = m.id" not in joins:
            joins.append("LEFT JOIN media_exif e ON e.media_id = m.id")
        where_clauses.append(
            "LOWER(TRIM(COALESCE(e.camera_make, '') || ' ' "
            "|| COALESCE(e.camera_model, ''))) = LOWER(?)"
        )
        params.append(str(smart_filter["camera"]).strip())


class CatalogRepository:
    """Data-access facade over SQLite catalog tables."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_stats(self) -> CatalogStats:
        with self._db.connection() as conn:
            schema_version = get_schema_version(conn)
            journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])
            sources_count = int(conn.execute("SELECT COUNT(*) FROM sources;").fetchone()[0])
            media_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM media_items "
                    "WHERE availability != 'trashed' AND is_live_companion = 0;"
                ).fetchone()[0]
            )
            albums_count = int(conn.execute("SELECT COUNT(*) FROM albums;").fetchone()[0])
            people_count = int(conn.execute("SELECT COUNT(*) FROM people;").fetchone()[0])
            return CatalogStats(
                schema_version=schema_version,
                journal_mode=journal_mode,
                sources_count=sources_count,
                media_count=media_count,
                albums_count=albums_count,
                people_count=people_count,
            )

    def list_sources(self) -> list[SourceRecord]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.name, s.source_type, s.volume_guid, s.volume_label, s.root_path,
                       s.status, s.last_scan_started_at, s.last_scan_completed_at,
                       s.created_at, s.updated_at,
                       COUNT(m.id) AS media_count
                FROM sources s
                LEFT JOIN media_items m
                    ON m.source_id = s.id AND m.availability != 'trashed'
                   AND m.is_live_companion = 0
                GROUP BY s.id
                ORDER BY s.name COLLATE NOCASE ASC;
                """
            ).fetchall()
            return [SourceRecord(**dict(row)) for row in rows]

    def create_source(
        self,
        *,
        name: str,
        source_type: str,
        root_path: str,
        volume_guid: str | None = None,
        volume_label: str | None = None,
        status: str = "online",
    ) -> SourceRecord:
        now = _utc_now_iso()
        source_id = str(uuid.uuid4())
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sources (
                    id, name, source_type, volume_guid, volume_label, root_path,
                    status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    source_id,
                    name.strip(),
                    source_type,
                    volume_guid,
                    volume_label,
                    root_path,
                    status,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    "source.registered",
                    "source",
                    source_id,
                    json.dumps(
                        {"name": name.strip(), "source_type": source_type, "root_path": root_path}
                    ),
                    now,
                ),
            )
        return SourceRecord(
            id=source_id,
            name=name.strip(),
            source_type=source_type,
            volume_guid=volume_guid,
            volume_label=volume_label,
            root_path=root_path,
            status=status,
            last_scan_started_at=None,
            last_scan_completed_at=None,
            created_at=now,
            updated_at=now,
            media_count=0,
        )

    def find_source_by_path(self, root_path: str) -> SourceRecord | None:
        """Return an existing source pointing to the same normalized folder path, if any."""
        target = os.path.normcase(os.path.normpath(root_path.strip()))
        for src in self.list_sources():
            if os.path.normcase(os.path.normpath(src.root_path.strip())) == target:
                return src
        return None

    def delete_source(self, source_id: str) -> bool:
        """Unregister an empty source record without touching any original files on disk."""
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM sources WHERE id = ?;", (source_id,))
            if cursor.rowcount == 0:
                return False
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                ("source.unregistered", "source", source_id, json.dumps({}), now),
            )
            return True

    def unregister_source_with_media(self, source_id: str) -> SourceUnregisterCleanup | None:
        """Remove a source and all its catalog records without touching original files on disk."""
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            src_row = conn.execute(
                "SELECT id, name FROM sources WHERE id = ?;",
                (source_id,),
            ).fetchone()
            if src_row is None:
                return None
            source_name = str(src_row["name"])

            media_rows = conn.execute(
                """
                SELECT id, thumb_sm_relpath, thumb_md_relpath,
                       video_sprite_relpath, motion_video_relpath
                FROM media_items
                WHERE source_id = ?;
                """,
                (source_id,),
            ).fetchall()

            media_ids: list[str] = []
            thumb_relpaths: list[str] = []
            preview_relpaths: list[str] = []
            for row in media_rows:
                media_ids.append(str(row["id"]))
                if row["thumb_sm_relpath"]:
                    thumb_relpaths.append(str(row["thumb_sm_relpath"]))
                if row["thumb_md_relpath"]:
                    thumb_relpaths.append(str(row["thumb_md_relpath"]))
                if row["video_sprite_relpath"]:
                    preview_relpaths.append(str(row["video_sprite_relpath"]))
                if row["motion_video_relpath"]:
                    preview_relpaths.append(str(row["motion_video_relpath"]))

            pv_rows = conn.execute(
                """
                SELECT mv.vector_key
                FROM media_vectors mv
                JOIN media_items m ON m.id = mv.media_id
                WHERE m.source_id = ?;
                """,
                (source_id,),
            ).fetchall()
            photo_vector_keys = [int(r["vector_key"]) for r in pv_rows]

            kf_rows = conn.execute(
                """
                SELECT vk.vector_id, vk.frame_thumb_relpath
                FROM video_keyframes vk
                JOIN media_items m ON m.id = vk.media_id
                WHERE m.source_id = ?;
                """,
                (source_id,),
            ).fetchall()
            video_vector_keys = [
                int(r["vector_id"]) for r in kf_rows if r["vector_id"] is not None
            ]
            for r in kf_rows:
                if r["frame_thumb_relpath"]:
                    preview_relpaths.append(str(r["frame_thumb_relpath"]))

            face_rows = conn.execute(
                """
                SELECT fd.id, fd.embedding_ref
                FROM face_detections fd
                JOIN media_items m ON m.id = fd.media_id
                WHERE m.source_id = ?;
                """,
                (source_id,),
            ).fetchall()
            face_ids = [str(r["id"]) for r in face_rows]
            face_embedding_refs = [
                str(r["embedding_ref"]) for r in face_rows if r["embedding_ref"]
            ]

            # Remove FTS5 entries in chunks (virtual table has no FK cascade)
            chunk_size = 450
            for idx in range(0, len(media_ids), chunk_size):
                chunk = media_ids[idx : idx + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"DELETE FROM media_fts WHERE media_id IN ({placeholders});",
                    chunk,
                )

            # Deleting media_items cascades cleanly to EXIF, pipeline, albums, faces,
            # keyframes, memories, duplicate_group_items, and media_vectors.
            conn.execute("DELETE FROM media_items WHERE source_id = ?;", (source_id,))

            # Rotate or clear any person cover_face_id pointing at a removed face
            conn.execute(
                """
                UPDATE people
                SET cover_face_id = (
                    SELECT fd.id FROM face_detections fd
                    WHERE fd.person_id = people.id
                      AND fd.assignment_source != 'user_ignored'
                    ORDER BY fd.det_confidence DESC
                    LIMIT 1
                ),
                updated_at = ?
                WHERE cover_face_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM face_detections fd WHERE fd.id = people.cover_face_id
                  );
                """,
                (now,),
            )

            # Remove any 0-photo ghost people left behind after unregistering this source
            self._prune_empty_people(conn)

            # Auto-resolve any open duplicate group left with <= 1 remaining item
            conn.execute(
                """
                UPDATE duplicate_groups
                SET status = 'resolved', updated_at = ?
                WHERE status = 'open'
                  AND id IN (
                      SELECT g.id
                      FROM duplicate_groups g
                      LEFT JOIN duplicate_group_items i ON i.group_id = g.id
                      WHERE g.status = 'open'
                      GROUP BY g.id
                      HAVING COUNT(i.media_id) <= 1
                  );
                """,
                (now,),
            )

            conn.execute("DELETE FROM sources WHERE id = ?;", (source_id,))
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    "source.unregistered",
                    "source",
                    source_id,
                    json.dumps(
                        {
                            "name": source_name,
                            "force": True,
                            "removed_media_count": len(media_ids),
                        }
                    ),
                    now,
                ),
            )

        return SourceUnregisterCleanup(
            source_id=source_id,
            source_name=source_name,
            media_ids=media_ids,
            thumb_relpaths=thumb_relpaths,
            preview_relpaths=preview_relpaths,
            photo_vector_keys=photo_vector_keys,
            video_vector_keys=video_vector_keys,
            face_ids=face_ids,
            face_embedding_refs=face_embedding_refs,
        )

    def list_media(
        self,
        *,
        limit: int = 120,
        offset: int = 0,
        source_id: str | None = None,
        media_type: str | None = None,
        year_month: str | None = None,
        search: str | None = None,
        favorites_only: bool = False,
        show_hidden: bool = False,
        album_id: str | None = None,
        person_id: str | None = None,
        geo_country: str | None = None,
        geo_state: str | None = None,
        geo_city: str | None = None,
        camera: str | None = None,
        include_missing: bool = False,
    ) -> tuple[list[MediaGridItem], int]:
        """Return a page of unified chronological media across all sources plus total count."""
        where_clauses: list[str] = [
            "m.is_hidden = 1" if show_hidden else "m.is_hidden = 0",
            "m.is_live_companion = 0",
        ]
        joins: list[str] = []
        params: list[object] = []

        if include_missing:
            where_clauses.append("m.availability IN ('available', 'offline', 'missing')")
        else:
            where_clauses.append("m.availability IN ('available', 'offline')")

        if favorites_only:
            where_clauses.append("m.is_favorite = 1")
        if source_id:
            where_clauses.append("m.source_id = ?")
            params.append(source_id)
        if media_type in ("photo", "video"):
            where_clauses.append("m.media_type = ?")
            params.append(media_type)
        if year_month and re.match(r"^\d{4}-\d{2}$", year_month):
            where_clauses.append("substr(m.captured_at_utc, 1, 7) = ?")
            params.append(year_month)
        if geo_country:
            where_clauses.append("LOWER(COALESCE(m.geo_country, '')) = LOWER(?)")
            params.append(geo_country)
        if geo_state:
            where_clauses.append("LOWER(COALESCE(m.geo_state, '')) = LOWER(?)")
            params.append(geo_state)
        if geo_city:
            where_clauses.append("LOWER(COALESCE(m.geo_city, '')) = LOWER(?)")
            params.append(geo_city)
        if person_id:
            where_clauses.append(
                "EXISTS (SELECT 1 FROM face_detections fd "
                "WHERE fd.media_id = m.id AND fd.person_id = ? "
                "AND fd.assignment_source != 'user_ignored')"
            )
            params.append(person_id)
        if camera:
            joins.append("LEFT JOIN media_exif e ON e.media_id = m.id")
            where_clauses.append(
                "LOWER(TRIM(COALESCE(e.camera_make, '') || ' ' "
                "|| COALESCE(e.camera_model, ''))) = LOWER(?)"
            )
            params.append(camera.strip())

        with self._db.connection() as conn:
            if album_id:
                alb_row = conn.execute(
                    "SELECT album_type, smart_filter_json FROM albums WHERE id = ?;",
                    (album_id,),
                ).fetchone()
                if alb_row is None:
                    return [], 0
                if str(alb_row["album_type"]) == "smart":
                    raw_filter = alb_row["smart_filter_json"]
                    smart = json.loads(str(raw_filter)) if raw_filter else {}
                    _apply_smart_filter_clauses(smart, where_clauses, joins, params)
                else:
                    joins.append("JOIN album_items ai ON ai.media_id = m.id")
                    where_clauses.append("ai.album_id = ?")
                    params.append(album_id)

            if search and search.strip():
                fts_query = _sanitize_fts_query(search)
                if fts_query:
                    joins.append("JOIN media_fts f ON f.media_id = m.id")
                    where_clauses.append("media_fts MATCH ?")
                    params.append(fts_query)

            join_sql = "\n".join(joins)
            where_sql = " AND ".join(where_clauses)

            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM media_items m
                    {join_sql}
                    WHERE {where_sql};
                    """,
                    params,
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT m.id, m.source_id, s.name AS source_name, s.status AS source_status,
                       m.relative_path, m.file_name, m.extension, m.media_type,
                       m.size_bytes, m.width, m.height, m.duration_ms,
                       m.captured_at_utc, m.date_source,
                       m.geo_country, m.geo_state, m.geo_city, m.thumbhash,
                       (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                       (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                       (m.video_sprite_relpath IS NOT NULL) AS has_video_sprite,
                       m.video_sprite_frames,
                       m.is_favorite, m.is_hidden, m.availability,
                       m.live_photo_group_id, m.motion_type
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                {join_sql}
                WHERE {where_sql}
                ORDER BY m.captured_at_utc DESC, m.id DESC
                LIMIT ? OFFSET ?;
                """,
                [*params, limit, offset],
            ).fetchall()

        return [_row_to_grid_item(row) for row in rows], total

    def list_media_buckets(
        self,
        *,
        source_id: str | None = None,
        media_type: str | None = None,
        favorites_only: bool = False,
        geo_state: str | None = None,
    ) -> list[TimelineBucket]:
        """Return YYYY-MM item counts for fast timeline scrubbing."""
        where_clauses = [
            "is_hidden = 0",
            "is_live_companion = 0",
            "availability IN ('available', 'offline')",
            "captured_at_utc IS NOT NULL",
        ]
        params: list[object] = []
        if source_id:
            where_clauses.append("source_id = ?")
            params.append(source_id)
        if media_type in ("photo", "video"):
            where_clauses.append("media_type = ?")
            params.append(media_type)
        if favorites_only:
            where_clauses.append("is_favorite = 1")
        if geo_state:
            where_clauses.append("LOWER(COALESCE(geo_state, '')) = LOWER(?)")
            params.append(geo_state)

        where_sql = " AND ".join(where_clauses)
        with self._db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT substr(captured_at_utc, 1, 7) AS year_month, COUNT(*) AS cnt
                FROM media_items
                WHERE {where_sql}
                GROUP BY year_month
                ORDER BY year_month DESC;
                """,
                params,
            ).fetchall()
        return [TimelineBucket(year_month=str(r["year_month"]), count=int(r["cnt"])) for r in rows]

    def get_facets(self) -> LibraryFacets:
        """Return dynamic filter facets (offline locations, cameras, favorites, hidden, dupes)."""
        with self._db.connection() as conn:
            state_rows = conn.execute(
                """
                SELECT geo_state, geo_country, COUNT(*) AS cnt
                FROM media_items
                WHERE availability IN ('available', 'offline')
                  AND is_hidden = 0
                  AND is_live_companion = 0
                  AND geo_state IS NOT NULL
                GROUP BY geo_state, geo_country
                ORDER BY cnt DESC, geo_state ASC
                LIMIT 50;
                """
            ).fetchall()
            country_rows = conn.execute(
                """
                SELECT geo_country, COUNT(*) AS cnt
                FROM media_items
                WHERE availability IN ('available', 'offline')
                  AND is_hidden = 0
                  AND is_live_companion = 0
                  AND geo_country IS NOT NULL
                GROUP BY geo_country
                ORDER BY cnt DESC, geo_country ASC
                LIMIT 50;
                """
            ).fetchall()
            camera_rows = conn.execute(
                """
                SELECT TRIM(COALESCE(e.camera_make, '') || ' ' || COALESCE(e.camera_model, ''))
                       AS cam_label,
                       COUNT(*) AS cnt
                FROM media_exif e
                JOIN media_items m ON m.id = e.media_id
                WHERE m.availability IN ('available', 'offline')
                  AND m.is_hidden = 0
                  AND m.is_live_companion = 0
                  AND TRIM(COALESCE(e.camera_make, '') || ' ' || COALESCE(e.camera_model, '')) != ''
                GROUP BY cam_label
                ORDER BY cnt DESC, cam_label ASC
                LIMIT 30;
                """
            ).fetchall()
            fav_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_items
                    WHERE availability IN ('available', 'offline')
                      AND is_hidden = 0 AND is_live_companion = 0 AND is_favorite = 1;
                    """
                ).fetchone()[0]
            )
            hidden_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM media_items
                    WHERE availability IN ('available', 'offline')
                      AND is_live_companion = 0 AND is_hidden = 1;
                    """
                ).fetchone()[0]
            )
            open_dupes = int(
                conn.execute(
                    "SELECT COUNT(*) FROM duplicate_groups WHERE status = 'open';"
                ).fetchone()[0]
            )

        return LibraryFacets(
            states=[
                FacetCount(
                    value=str(r["geo_state"]),
                    label=(
                        f"{r['geo_state']}, {r['geo_country']}"
                        if r["geo_country"]
                        else str(r["geo_state"])
                    ),
                    count=int(r["cnt"]),
                )
                for r in state_rows
            ],
            countries=[
                FacetCount(
                    value=str(r["geo_country"]),
                    label=str(r["geo_country"]),
                    count=int(r["cnt"]),
                )
                for r in country_rows
            ],
            cameras=[
                FacetCount(
                    value=str(r["cam_label"]),
                    label=str(r["cam_label"]),
                    count=int(r["cnt"]),
                )
                for r in camera_rows
            ],
            favorites_count=fav_count,
            hidden_count=hidden_count,
            open_duplicates_count=open_dupes,
        )

    def get_media_detail(self, media_id: str) -> MediaDetailRecord | None:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT m.id, m.source_id, s.name AS source_name, s.status AS source_status,
                       m.relative_path, m.file_name, m.extension, m.media_type,
                       m.size_bytes, m.width, m.height, m.orientation, m.duration_ms,
                       m.captured_at_utc, m.captured_tz_offset, m.date_source,
                       m.gps_lat, m.gps_lon, m.geo_country, m.geo_state, m.geo_city,
                       m.geo_locality, m.user_caption, m.blur_score, m.thumbhash,
                       (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                       (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                       m.is_favorite, m.is_hidden, m.availability,
                       m.live_photo_group_id, m.motion_type,
                       e.camera_make, e.camera_model, e.lens_model, e.iso, e.aperture,
                       e.shutter_speed, e.focal_length, e.video_codec, e.audio_codec, e.fps,
                       COALESCE(p.thumb_state, 'pending') AS thumb_state, p.last_error
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                LEFT JOIN media_exif e ON e.media_id = m.id
                LEFT JOIN media_pipeline_state p ON p.media_id = m.id
                WHERE m.id = ?;
                """,
                (media_id,),
            ).fetchone()
            if row is None:
                return None
            alb_rows = conn.execute(
                "SELECT album_id FROM album_items WHERE media_id = ?;", (media_id,)
            ).fetchall()
            face_rows = conn.execute(
                """
                SELECT fd.id, fd.media_id, fd.person_id, p.display_name AS person_name,
                       COALESCE(p.is_self, 0) AS person_is_self,
                       fd.bbox_x, fd.bbox_y, fd.bbox_w, fd.bbox_h,
                       fd.det_confidence, fd.quality_score, fd.assignment_source
                FROM face_detections fd
                LEFT JOIN people p ON p.id = fd.person_id
                WHERE fd.media_id = ? AND fd.assignment_source != 'user_ignored'
                ORDER BY fd.bbox_x ASC;
                """,
                (media_id,),
            ).fetchall()

        grid_item = _row_to_grid_item(row)
        return MediaDetailRecord(
            item=grid_item,
            captured_tz_offset=(
                str(row["captured_tz_offset"]) if row["captured_tz_offset"] else None
            ),
            orientation=int(row["orientation"] or 1),
            gps_lat=float(row["gps_lat"]) if row["gps_lat"] is not None else None,
            gps_lon=float(row["gps_lon"]) if row["gps_lon"] is not None else None,
            geo_locality=str(row["geo_locality"]) if row["geo_locality"] else None,
            user_caption=str(row["user_caption"]) if row["user_caption"] else None,
            blur_score=float(row["blur_score"]) if row["blur_score"] is not None else None,
            camera_make=str(row["camera_make"]) if row["camera_make"] else None,
            camera_model=str(row["camera_model"]) if row["camera_model"] else None,
            lens_model=str(row["lens_model"]) if row["lens_model"] else None,
            iso=int(row["iso"]) if row["iso"] is not None else None,
            aperture=float(row["aperture"]) if row["aperture"] is not None else None,
            shutter_speed=str(row["shutter_speed"]) if row["shutter_speed"] else None,
            focal_length=float(row["focal_length"]) if row["focal_length"] is not None else None,
            video_codec=str(row["video_codec"]) if row["video_codec"] else None,
            audio_codec=str(row["audio_codec"]) if row["audio_codec"] else None,
            fps=float(row["fps"]) if row["fps"] is not None else None,
            thumb_state=str(row["thumb_state"]),
            last_error=str(row["last_error"]) if row["last_error"] else None,
            album_ids=[str(r["album_id"]) for r in alb_rows],
            faces=[
                FaceDetectionRecord(
                    id=str(fr["id"]),
                    media_id=str(fr["media_id"]),
                    person_id=str(fr["person_id"]) if fr["person_id"] else None,
                    person_name=str(fr["person_name"]) if fr["person_name"] else None,
                    person_is_self=bool(fr["person_is_self"]),
                    bbox_x=float(fr["bbox_x"]),
                    bbox_y=float(fr["bbox_y"]),
                    bbox_w=float(fr["bbox_w"]),
                    bbox_h=float(fr["bbox_h"]),
                    det_confidence=float(fr["det_confidence"]),
                    quality_score=(
                        float(fr["quality_score"]) if fr["quality_score"] is not None else None
                    ),
                    assignment_source=str(fr["assignment_source"]),
                )
                for fr in face_rows
            ],
        )

    def update_media_metadata(
        self,
        media_id: str,
        updates: dict[str, Any],
    ) -> MediaDetailRecord | None:
        """Apply non-destructive DB overrides (favorite, hidden, caption, date, location)."""
        now = _utc_now_iso()
        set_parts: list[str] = []
        params: list[object] = []

        if "is_favorite" in updates:
            set_parts.append("is_favorite = ?")
            params.append(1 if updates["is_favorite"] else 0)
        if "is_hidden" in updates:
            set_parts.append("is_hidden = ?")
            params.append(1 if updates["is_hidden"] else 0)
        if "user_caption" in updates:
            set_parts.append("user_caption = ?")
            val = updates["user_caption"]
            params.append(str(val).strip() if val is not None and str(val).strip() else None)
        if "captured_at_utc" in updates and updates["captured_at_utc"]:
            set_parts.append("captured_at_utc = ?")
            params.append(str(updates["captured_at_utc"]))
            set_parts.append("date_source = 'user_override'")
        for geo_col in ("geo_country", "geo_state", "geo_city", "geo_locality"):
            if geo_col in updates:
                val = updates[geo_col]
                cleaned = str(val).strip() if val is not None and str(val).strip() else None
                set_parts.append(f"{geo_col} = ?")
                params.append(cleaned)

        if not set_parts:
            return self.get_media_detail(media_id)

        set_parts.append("updated_at = ?")
        params.append(now)
        params.append(media_id)

        with self._db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE media_items SET {', '.join(set_parts)} WHERE id = ?;",
                params,
            )
            if cursor.rowcount == 0:
                return None
            self._refresh_media_fts(conn, media_id)

        return self.get_media_detail(media_id)

    def batch_update_media(
        self,
        media_ids: list[str],
        *,
        is_favorite: bool | None = None,
        is_hidden: bool | None = None,
    ) -> int:
        if not media_ids:
            return 0
        set_parts: list[str] = []
        params: list[object] = []
        if is_favorite is not None:
            set_parts.append("is_favorite = ?")
            params.append(1 if is_favorite else 0)
        if is_hidden is not None:
            set_parts.append("is_hidden = ?")
            params.append(1 if is_hidden else 0)
        if not set_parts:
            return 0

        set_parts.append("updated_at = ?")
        params.append(_utc_now_iso())
        placeholders = ",".join("?" for _ in media_ids)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE media_items SET {', '.join(set_parts)} WHERE id IN ({placeholders});",
                [*params, *media_ids],
            )
            return int(cursor.rowcount)

    def _refresh_media_fts(self, conn: sqlite3.Connection, media_id: str) -> None:
        row = conn.execute(
            """
            SELECT file_name, user_caption, geo_country, geo_state, geo_city, geo_locality, ocr_text
            FROM media_items
            WHERE id = ?;
            """,
            (media_id,),
        ).fetchone()
        if row is None:
            return
        album_rows = conn.execute(
            """
            SELECT a.title
            FROM albums a
            JOIN album_items ai ON ai.album_id = a.id
            WHERE ai.media_id = ?;
            """,
            (media_id,),
        ).fetchall()
        album_text = " ".join(str(r["title"]) for r in album_rows)
        geo_text = format_geo_text(
            row["geo_country"], row["geo_state"], row["geo_city"], row["geo_locality"]
        )
        conn.execute(
            """
            UPDATE media_fts
            SET file_name = ?,
                user_caption = ?,
                geo_text = ?,
                album_text = ?,
                ocr_text = ?
            WHERE media_id = ?;
            """,
            (
                str(row["file_name"]),
                str(row["user_caption"] or ""),
                geo_text,
                album_text,
                str(row["ocr_text"] or ""),
                media_id,
            ),
        )

    # --- Virtual Manual & Smart Albums ---

    def _count_smart_album(
        self,
        conn: sqlite3.Connection,
        smart_filter: dict[str, Any],
    ) -> tuple[int, str | None]:
        where_clauses = ["m.is_hidden = 0", "m.availability IN ('available', 'offline')"]
        joins: list[str] = []
        params: list[object] = []
        _apply_smart_filter_clauses(smart_filter, where_clauses, joins, params)
        join_sql = "\n".join(joins)
        where_sql = " AND ".join(where_clauses)
        cnt = int(
            conn.execute(
                f"SELECT COUNT(*) FROM media_items m {join_sql} WHERE {where_sql};",
                params,
            ).fetchone()[0]
        )
        cover_row = conn.execute(
            f"""
            SELECT m.id
            FROM media_items m
            {join_sql}
            WHERE {where_sql}
            ORDER BY m.captured_at_utc DESC, m.id DESC
            LIMIT 1;
            """,
            params,
        ).fetchone()
        return cnt, str(cover_row["id"]) if cover_row else None

    def list_albums(self) -> list[AlbumRecord]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.title, a.description, a.album_type, a.smart_filter_json,
                       a.cover_media_id, a.created_at, a.updated_at,
                       COUNT(ai.media_id) AS manual_count,
                       (
                           SELECT m.id
                           FROM album_items ai2
                           JOIN media_items m ON m.id = ai2.media_id
                           WHERE ai2.album_id = a.id
                             AND m.availability IN ('available', 'offline')
                           ORDER BY m.captured_at_utc DESC
                           LIMIT 1
                       ) AS fallback_cover_id
                FROM albums a
                LEFT JOIN album_items ai ON ai.album_id = a.id
                LEFT JOIN media_items m_cnt
                    ON m_cnt.id = ai.media_id AND m_cnt.availability IN ('available', 'offline')
                GROUP BY a.id
                ORDER BY a.updated_at DESC, a.title COLLATE NOCASE ASC;
                """
            ).fetchall()

            results: list[AlbumRecord] = []
            for row in rows:
                atype = str(row["album_type"])
                smart = (
                    json.loads(str(row["smart_filter_json"]))
                    if row["smart_filter_json"]
                    else None
                )
                if atype == "smart":
                    item_count, auto_cover = self._count_smart_album(conn, smart or {})
                    cover_id = str(row["cover_media_id"]) if row["cover_media_id"] else auto_cover
                else:
                    item_count = int(row["manual_count"])
                    cover_id = (
                        str(row["cover_media_id"])
                        if row["cover_media_id"]
                        else (str(row["fallback_cover_id"]) if row["fallback_cover_id"] else None)
                    )
                results.append(
                    AlbumRecord(
                        id=str(row["id"]),
                        title=str(row["title"]),
                        description=str(row["description"]) if row["description"] else None,
                        album_type=atype,
                        smart_filter=smart,
                        cover_media_id=cover_id,
                        item_count=item_count,
                        created_at=str(row["created_at"]),
                        updated_at=str(row["updated_at"]),
                    )
                )
        return results

    def create_album(
        self,
        *,
        title: str,
        description: str | None = None,
        album_type: str = "manual",
        smart_filter: dict[str, Any] | None = None,
    ) -> AlbumRecord:
        now = _utc_now_iso()
        album_id = str(uuid.uuid4())
        smart_json = json.dumps(smart_filter) if album_type == "smart" else None
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO albums (
                    id, title, description, album_type, smart_filter_json,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (album_id, title.strip(), description, album_type, smart_json, now, now),
            )
        return next(a for a in self.list_albums() if a.id == album_id)

    def update_album(self, album_id: str, updates: dict[str, Any]) -> AlbumRecord | None:
        now = _utc_now_iso()
        set_parts: list[str] = []
        params: list[object] = []

        if "title" in updates and updates["title"]:
            set_parts.append("title = ?")
            params.append(str(updates["title"]).strip())
        if "description" in updates:
            set_parts.append("description = ?")
            params.append(updates["description"])
        if "cover_media_id" in updates:
            set_parts.append("cover_media_id = ?")
            params.append(updates["cover_media_id"])
        if "smart_filter" in updates:
            set_parts.append("smart_filter_json = ?")
            params.append(
                json.dumps(updates["smart_filter"]) if updates["smart_filter"] is not None else None
            )

        if not set_parts:
            return next((a for a in self.list_albums() if a.id == album_id), None)

        set_parts.append("updated_at = ?")
        params.append(now)
        params.append(album_id)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE albums SET {', '.join(set_parts)} WHERE id = ?;",
                params,
            )
            if cursor.rowcount == 0:
                return None
            if "title" in updates:
                mids = [
                    str(r["media_id"])
                    for r in conn.execute(
                        "SELECT media_id FROM album_items WHERE album_id = ?;", (album_id,)
                    ).fetchall()
                ]
                for mid in mids:
                    self._refresh_media_fts(conn, mid)

        return next((a for a in self.list_albums() if a.id == album_id), None)

    def delete_album(self, album_id: str) -> bool:
        """Delete a virtual album and its links without ever touching original media files."""
        with self._db.transaction() as conn:
            mids = [
                str(r["media_id"])
                for r in conn.execute(
                    "SELECT media_id FROM album_items WHERE album_id = ?;", (album_id,)
                ).fetchall()
            ]
            cursor = conn.execute("DELETE FROM albums WHERE id = ?;", (album_id,))
            if cursor.rowcount == 0:
                return False
            for mid in mids:
                self._refresh_media_fts(conn, mid)
            return True

    def add_items_to_album(self, album_id: str, media_ids: list[str]) -> int:
        now = _utc_now_iso()
        added = 0
        with self._db.transaction() as conn:
            alb = conn.execute(
                "SELECT album_type FROM albums WHERE id = ?;", (album_id,)
            ).fetchone()
            if alb is None:
                raise KeyError(f"Album '{album_id}' not found.")
            if str(alb["album_type"]) != "manual":
                raise ValueError("Cannot manually add items to a smart rule-based album.")

            for mid in media_ids:
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO album_items (album_id, media_id, added_at)
                    VALUES (?, ?, ?);
                    """,
                    (album_id, mid, now),
                )
                if cursor.rowcount > 0:
                    added += 1
                    self._refresh_media_fts(conn, mid)
            conn.execute("UPDATE albums SET updated_at = ? WHERE id = ?;", (now, album_id))
        return added

    def remove_items_from_album(self, album_id: str, media_ids: list[str]) -> int:
        if not media_ids:
            return 0
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in media_ids)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM album_items WHERE album_id = ? AND media_id IN ({placeholders});",
                [album_id, *media_ids],
            )
            for mid in media_ids:
                self._refresh_media_fts(conn, mid)
            conn.execute("UPDATE albums SET updated_at = ? WHERE id = ?;", (now, album_id))
            return int(cursor.rowcount)

    # --- Duplicate Groups ---

    def list_duplicate_groups(
        self,
        *,
        match_type: str | None = None,
        status: str = "open",
    ) -> list[DuplicateGroupRecord]:
        where = ["status = ?"]
        params: list[object] = [status]
        if match_type in ("exact", "near"):
            where.append("match_type = ?")
            params.append(match_type)

        with self._db.connection() as conn:
            group_rows = conn.execute(
                f"""
                SELECT id, match_type, status, created_at, updated_at
                FROM duplicate_groups
                WHERE {' AND '.join(where)}
                ORDER BY match_type ASC, created_at DESC;
                """,
                params,
            ).fetchall()

            groups: list[DuplicateGroupRecord] = []
            for g in group_rows:
                gid = str(g["id"])
                member_rows = conn.execute(
                    """
                    SELECT dgi.similarity_score, dgi.is_recommended_keep, m.blur_score,
                           m.id, m.source_id, s.name AS source_name, s.status AS source_status,
                           m.relative_path, m.file_name, m.extension, m.media_type,
                           m.size_bytes, m.width, m.height, m.duration_ms,
                           m.captured_at_utc, m.date_source,
                           m.geo_country, m.geo_state, m.geo_city, m.thumbhash,
                           (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                           (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                           m.is_favorite, m.is_hidden, m.availability,
                           m.live_photo_group_id, m.motion_type
                    FROM duplicate_group_items dgi
                    JOIN media_items m ON m.id = dgi.media_id
                    JOIN sources s ON s.id = m.source_id
                    WHERE dgi.group_id = ?
                      AND m.availability IN ('available', 'offline')
                      AND m.is_live_companion = 0
                    ORDER BY dgi.is_recommended_keep DESC, m.size_bytes DESC;
                    """,
                    (gid,),
                ).fetchall()
                if len(member_rows) < 2 and status == "open":
                    continue
                groups.append(
                    DuplicateGroupRecord(
                        id=gid,
                        match_type=str(g["match_type"]),
                        status=str(g["status"]),
                        created_at=str(g["created_at"]),
                        updated_at=str(g["updated_at"]),
                        items=[
                            DuplicateMemberRecord(
                                media=_row_to_grid_item(mr),
                                similarity_score=float(mr["similarity_score"]),
                                is_recommended_keep=bool(mr["is_recommended_keep"]),
                                blur_score=(
                                    float(mr["blur_score"])
                                    if mr["blur_score"] is not None
                                    else None
                                ),
                            )
                            for mr in member_rows
                        ],
                    )
                )
        return groups

    def dismiss_duplicate_group(self, group_id: str) -> bool:
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE duplicate_groups
                SET status = 'dismissed', updated_at = ?
                WHERE id = ?;
                """,
                (now, group_id),
            )
            return cursor.rowcount > 0

    # --- People & Biometric Governance (Milestone 4) ---

    def _prune_empty_people(self, conn: sqlite3.Connection) -> int:
        """Delete ghost people with 0 active faces across available/offline media."""
        cursor = conn.execute(
            """
            DELETE FROM people
            WHERE NOT EXISTS (
                SELECT 1
                FROM face_detections fd
                JOIN media_items m ON m.id = fd.media_id
                WHERE fd.person_id = people.id
                  AND fd.assignment_source != 'user_ignored'
                  AND m.availability IN ('available', 'offline')
            );
            """
        )
        return int(cursor.rowcount)

    def list_people(self, *, include_hidden: bool = False) -> list[PersonRecord]:
        hidden_clause = "" if include_hidden else "WHERE p.is_hidden = 0"
        with self._db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT p.id, p.display_name, p.is_self, p.is_hidden, p.cover_face_id,
                       p.created_at, p.updated_at,
                       COUNT(m.id) AS face_count,
                       COUNT(DISTINCT CASE WHEN m.id IS NOT NULL THEN fd.media_id END)
                           AS photo_count
                FROM people p
                LEFT JOIN face_detections fd
                    ON fd.person_id = p.id AND fd.assignment_source != 'user_ignored'
                LEFT JOIN media_items m
                    ON m.id = fd.media_id AND m.availability IN ('available', 'offline')
                {hidden_clause}
                GROUP BY p.id
                HAVING COUNT(m.id) > 0
                ORDER BY p.is_self DESC,
                         (p.display_name IS NULL) ASC,
                         photo_count DESC,
                         p.display_name COLLATE NOCASE ASC;
                """
            ).fetchall()
        return [
            PersonRecord(
                id=str(r["id"]),
                display_name=str(r["display_name"]) if r["display_name"] else None,
                is_self=bool(r["is_self"]),
                is_hidden=bool(r["is_hidden"]),
                cover_face_id=str(r["cover_face_id"]) if r["cover_face_id"] else None,
                face_count=int(r["face_count"]),
                photo_count=int(r["photo_count"]),
                created_at=str(r["created_at"]),
                updated_at=str(r["updated_at"]),
            )
            for r in rows
        ]

    def get_person(self, person_id: str) -> PersonRecord | None:
        return next((p for p in self.list_people(include_hidden=True) if p.id == person_id), None)

    def list_person_faces(self, person_id: str) -> list[FaceDetectionRecord]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT fd.id, fd.media_id, fd.person_id, p.display_name AS person_name,
                       COALESCE(p.is_self, 0) AS person_is_self,
                       fd.bbox_x, fd.bbox_y, fd.bbox_w, fd.bbox_h,
                       fd.det_confidence, fd.quality_score, fd.assignment_source,
                       m.file_name, m.captured_at_utc
                FROM face_detections fd
                JOIN media_items m ON m.id = fd.media_id
                LEFT JOIN people p ON p.id = fd.person_id
                WHERE fd.person_id = ?
                  AND fd.assignment_source != 'user_ignored'
                  AND m.availability IN ('available', 'offline')
                ORDER BY m.captured_at_utc DESC, fd.det_confidence DESC;
                """,
                (person_id,),
            ).fetchall()
        return [
            FaceDetectionRecord(
                id=str(r["id"]),
                media_id=str(r["media_id"]),
                person_id=str(r["person_id"]) if r["person_id"] else None,
                person_name=str(r["person_name"]) if r["person_name"] else None,
                person_is_self=bool(r["person_is_self"]),
                bbox_x=float(r["bbox_x"]),
                bbox_y=float(r["bbox_y"]),
                bbox_w=float(r["bbox_w"]),
                bbox_h=float(r["bbox_h"]),
                det_confidence=float(r["det_confidence"]),
                quality_score=(
                    float(r["quality_score"]) if r["quality_score"] is not None else None
                ),
                assignment_source=str(r["assignment_source"]),
                file_name=str(r["file_name"]),
                captured_at_utc=str(r["captured_at_utc"]) if r["captured_at_utc"] else None,
            )
            for r in rows
        ]

    def update_person(self, person_id: str, updates: dict[str, Any]) -> PersonRecord | None:
        now = _utc_now_iso()
        set_parts: list[str] = []
        params: list[object] = []

        if "display_name" in updates:
            raw_name = updates["display_name"]
            cleaned = (
                str(raw_name).strip()
                if raw_name is not None and str(raw_name).strip()
                else None
            )
            set_parts.append("display_name = ?")
            params.append(cleaned)
        if "is_self" in updates:
            set_parts.append("is_self = ?")
            params.append(1 if updates["is_self"] else 0)
        if "is_hidden" in updates:
            set_parts.append("is_hidden = ?")
            params.append(1 if updates["is_hidden"] else 0)
        if "cover_face_id" in updates:
            set_parts.append("cover_face_id = ?")
            params.append(updates["cover_face_id"])

        if not set_parts:
            return self.get_person(person_id)

        set_parts.append("updated_at = ?")
        params.append(now)
        params.append(person_id)

        with self._db.transaction() as conn:
            if updates.get("is_self"):
                conn.execute(
                    "UPDATE people SET is_self = 0, updated_at = ? WHERE id != ?;",
                    (now, person_id),
                )
            cursor = conn.execute(
                f"UPDATE people SET {', '.join(set_parts)} WHERE id = ?;",
                params,
            )
            if cursor.rowcount == 0:
                return None

            mids = [
                str(r["media_id"])
                for r in conn.execute(
                    "SELECT DISTINCT media_id FROM face_detections WHERE person_id = ?;",
                    (person_id,),
                ).fetchall()
            ]
            refresh_people_fts_for_media(conn, mids)

        return self.get_person(person_id)

    def merge_people(
        self,
        *,
        target_person_id: str,
        source_person_ids: list[str],
    ) -> PersonRecord:
        """Merge source people into target person with permanent MUST_LINK user confirmation."""
        src_ids = [sid for sid in dict.fromkeys(source_person_ids) if sid != target_person_id]
        if not src_ids:
            target = self.get_person(target_person_id)
            if target is None:
                raise KeyError(f"Target person '{target_person_id}' not found.")
            return target

        now = _utc_now_iso()
        with self._db.transaction() as conn:
            if (
                conn.execute("SELECT 1 FROM people WHERE id = ?;", (target_person_id,)).fetchone()
                is None
            ):
                raise KeyError(f"Target person '{target_person_id}' not found.")

            target_faces = [
                str(r["id"])
                for r in conn.execute(
                    "SELECT id FROM face_detections WHERE person_id = ? LIMIT 15;",
                    (target_person_id,),
                ).fetchall()
            ]
            src_placeholders = ",".join("?" for _ in src_ids)
            moving_faces = [
                str(r["id"])
                for r in conn.execute(
                    f"SELECT id FROM face_detections WHERE person_id IN ({src_placeholders});",
                    src_ids,
                ).fetchall()
            ]
            affected_media = [
                str(r["media_id"])
                for r in conn.execute(
                    f"SELECT DISTINCT media_id FROM face_detections "
                    f"WHERE person_id IN ({src_placeholders}) OR person_id = ?;",
                    [*src_ids, target_person_id],
                ).fetchall()
            ]

            # Reassign faces to target person as user_confirmed
            conn.execute(
                f"""
                UPDATE face_detections
                SET person_id = ?, cluster_id = ?, assignment_source = 'user_confirmed',
                    updated_at = ?
                WHERE person_id IN ({src_placeholders});
                """,
                [target_person_id, target_person_id, now, *src_ids],
            )
            conn.execute(
                """
                UPDATE face_detections
                SET assignment_source = 'user_confirmed', updated_at = ?
                WHERE person_id = ? AND assignment_source = 'auto';
                """,
                (now, target_person_id),
            )

            # Record MUST_LINK constraints and clear any conflicting CANNOT_LINK
            anchor = (
                target_faces[0]
                if target_faces
                else (moving_faces[0] if moving_faces else None)
            )
            if anchor:
                for fid in moving_faces[:25]:
                    if fid == anchor:
                        continue
                    a, b = sorted((anchor, fid))
                    conn.execute(
                        "DELETE FROM face_constraints WHERE face_id_a = ? AND face_id_b = ?;",
                        (a, b),
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO face_constraints (
                            id, face_id_a, face_id_b, constraint_type, created_at
                        )
                        VALUES (?, ?, ?, 'must_link', ?);
                        """,
                        (str(uuid.uuid4()), a, b, now),
                    )

            # Preserve is_self, display_name, and cover_face_id if target lacks them
            target_meta = conn.execute(
                "SELECT display_name, cover_face_id FROM people WHERE id = ?;",
                (target_person_id,),
            ).fetchone()
            src_meta = conn.execute(
                f"""
                SELECT MAX(is_self) AS had_self,
                       MAX(display_name) AS src_name,
                       MAX(cover_face_id) AS src_cover
                FROM people WHERE id IN ({src_placeholders});
                """,
                src_ids,
            ).fetchone()
            if src_meta and src_meta["had_self"]:
                conn.execute(
                    "UPDATE people SET is_self = 1, updated_at = ? WHERE id = ?;",
                    (now, target_person_id),
                )
            if (
                target_meta
                and not target_meta["display_name"]
                and src_meta
                and src_meta["src_name"]
            ):
                conn.execute(
                    "UPDATE people SET display_name = ?, updated_at = ? WHERE id = ?;",
                    (str(src_meta["src_name"]), now, target_person_id),
                )
            if (
                target_meta
                and not target_meta["cover_face_id"]
                and src_meta
                and src_meta["src_cover"]
            ):
                conn.execute(
                    "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?;",
                    (str(src_meta["src_cover"]), now, target_person_id),
                )

            conn.execute(f"DELETE FROM people WHERE id IN ({src_placeholders});", src_ids)
            conn.execute("UPDATE people SET updated_at = ? WHERE id = ?;", (now, target_person_id))
            refresh_people_fts_for_media(conn, affected_media)
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    "people.merged",
                    "person",
                    target_person_id,
                    json.dumps({"merged_source_ids": src_ids, "faces_moved": len(moving_faces)}),
                    now,
                ),
            )

        merged = self.get_person(target_person_id)
        assert merged is not None
        return merged

    def detach_faces(
        self,
        *,
        person_id: str,
        face_ids: list[str],
        target_person_id: str | None = None,
    ) -> PersonRecord:
        """Split faces out of `person_id` (or move straight into `target_person_id`)."""
        unique_faces = list(dict.fromkeys(face_ids))
        if not unique_faces:
            raise ValueError("At least one face_id must be specified.")
        if target_person_id is not None and target_person_id == person_id:
            raise ValueError("Target person must be different from the current person.")

        now = _utc_now_iso()
        with self._db.transaction() as conn:
            f_placeholders = ",".join("?" for _ in unique_faces)
            existing_faces = [
                str(r["id"])
                for r in conn.execute(
                    f"SELECT id FROM face_detections WHERE id IN ({f_placeholders});",
                    unique_faces,
                ).fetchall()
            ]
            if not existing_faces:
                raise KeyError("None of the specified face_ids were found.")
            unique_faces = existing_faces
            f_placeholders = ",".join("?" for _ in unique_faces)

            remaining_in_old = [
                str(r["id"])
                for r in conn.execute(
                    f"""
                    SELECT id FROM face_detections
                    WHERE person_id = ? AND id NOT IN ({f_placeholders})
                      AND assignment_source != 'user_ignored'
                    ORDER BY det_confidence DESC
                    LIMIT 20;
                    """,
                    [person_id, *unique_faces],
                ).fetchall()
            ]
            affected_media = [
                str(r["media_id"])
                for r in conn.execute(
                    f"SELECT DISTINCT media_id FROM face_detections "
                    f"WHERE id IN ({f_placeholders});",
                    unique_faces,
                ).fetchall()
            ]

            dest_pid = target_person_id
            target_existing_faces: list[str] = []
            if dest_pid is None:
                dest_pid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO people (
                        id, display_name, is_self, is_hidden, cover_face_id,
                        created_at, updated_at
                    )
                    VALUES (?, NULL, 0, 0, ?, ?, ?);
                    """,
                    (dest_pid, unique_faces[0], now, now),
                )
            else:
                target_row = conn.execute(
                    "SELECT cover_face_id FROM people WHERE id = ?;", (dest_pid,)
                ).fetchone()
                if target_row is None:
                    raise KeyError(f"Target person '{dest_pid}' not found.")
                target_existing_faces = [
                    str(r["id"])
                    for r in conn.execute(
                        """
                        SELECT id FROM face_detections
                        WHERE person_id = ? AND assignment_source != 'user_ignored'
                        ORDER BY det_confidence DESC
                        LIMIT 15;
                        """,
                        (dest_pid,),
                    ).fetchall()
                ]
                if not target_row["cover_face_id"]:
                    conn.execute(
                        "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?;",
                        (unique_faces[0], now, dest_pid),
                    )

            conn.execute(
                f"""
                UPDATE face_detections
                SET person_id = ?, cluster_id = ?, assignment_source = 'user_confirmed',
                    updated_at = ?
                WHERE id IN ({f_placeholders});
                """,
                [dest_pid, dest_pid, now, *unique_faces],
            )

            # If moved directly into an existing person, add MUST_LINK locks and clear stale locks
            if target_existing_faces:
                dest_anchor = target_existing_faces[0]
                for moved_fid in unique_faces:
                    for existing_fid in target_existing_faces:
                        if moved_fid == existing_fid:
                            continue
                        a, b = sorted((moved_fid, existing_fid))
                        conn.execute(
                            "DELETE FROM face_constraints "
                            "WHERE face_id_a = ? AND face_id_b = ? "
                            "AND constraint_type = 'cannot_link';",
                            (a, b),
                        )
                    if moved_fid != dest_anchor:
                        a, b = sorted((moved_fid, dest_anchor))
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO face_constraints (
                                id, face_id_a, face_id_b, constraint_type, created_at
                            )
                            VALUES (?, ?, ?, 'must_link', ?);
                            """,
                            (str(uuid.uuid4()), a, b, now),
                        )

            # Permanent CANNOT_LINK locks between detached faces and remaining faces of old person
            for detached_fid in unique_faces:
                for kept_fid in remaining_in_old:
                    a, b = sorted((detached_fid, kept_fid))
                    conn.execute(
                        "DELETE FROM face_constraints WHERE face_id_a = ? AND face_id_b = ?;",
                        (a, b),
                    )
                    conn.execute(
                        """
                        INSERT INTO face_constraints (
                            id, face_id_a, face_id_b, constraint_type, created_at
                        )
                        VALUES (?, ?, ?, 'cannot_link', ?);
                        """,
                        (str(uuid.uuid4()), a, b, now),
                    )

            # Update old person cover if their cover face was detached
            old_row = conn.execute(
                "SELECT cover_face_id FROM people WHERE id = ?;", (person_id,)
            ).fetchone()
            if old_row and old_row["cover_face_id"] in unique_faces:
                next_cover = remaining_in_old[0] if remaining_in_old else None
                conn.execute(
                    "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?;",
                    (next_cover, now, person_id),
                )

            self._prune_empty_people(conn)
            refresh_people_fts_for_media(conn, affected_media)

        dest = self.get_person(dest_pid)
        assert dest is not None
        return dest

    def ignore_faces(self, face_ids: list[str]) -> int:
        if not face_ids:
            return 0
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in face_ids)
        with self._db.transaction() as conn:
            affected_media = [
                str(r["media_id"])
                for r in conn.execute(
                    f"SELECT DISTINCT media_id FROM face_detections WHERE id IN ({placeholders});",
                    face_ids,
                ).fetchall()
            ]
            affected_people = [
                str(r["id"])
                for r in conn.execute(
                    f"SELECT id FROM people WHERE cover_face_id IN ({placeholders});",
                    face_ids,
                ).fetchall()
            ]
            cursor = conn.execute(
                f"""
                UPDATE face_detections
                SET person_id = NULL, assignment_source = 'user_ignored', updated_at = ?
                WHERE id IN ({placeholders});
                """,
                [now, *face_ids],
            )
            for pid in affected_people:
                best = conn.execute(
                    """
                    SELECT id FROM face_detections
                    WHERE person_id = ? AND assignment_source != 'user_ignored'
                    ORDER BY det_confidence DESC
                    LIMIT 1;
                    """,
                    (pid,),
                ).fetchone()
                conn.execute(
                    "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?;",
                    (str(best["id"]) if best else None, now, pid),
                )
            self._prune_empty_people(conn)
            refresh_people_fts_for_media(conn, affected_media)
            return int(cursor.rowcount)

    def clear_all_person_names(self) -> dict[str, int]:
        """Clear all custom names & 'Me' flags and remove 0-photo ghost people (keeps faces)."""
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            names_cleared = int(
                conn.execute(
                    "SELECT COUNT(*) FROM people WHERE display_name IS NOT NULL OR is_self = 1;"
                ).fetchone()[0]
            )
            conn.execute(
                "UPDATE people SET display_name = NULL, is_self = 0, updated_at = ?;",
                (now,),
            )
            empty_removed = self._prune_empty_people(conn)
            conn.execute("UPDATE media_fts SET people_text = '';")
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    "people.names_cleared",
                    "system",
                    None,
                    json.dumps(
                        {
                            "names_cleared": names_cleared,
                            "empty_removed": empty_removed,
                        }
                    ),
                    now,
                ),
            )
        return {
            "names_cleared": names_cleared,
            "empty_removed": empty_removed,
        }

    def delete_empty_person(self, person_id: str) -> bool:
        """Delete a 0-photo ghost person record; raises ValueError if active faces remain."""
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            exists = conn.execute(
                "SELECT id FROM people WHERE id = ?;",
                (person_id,),
            ).fetchone()
            if exists is None:
                return False
            active_faces = int(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM face_detections fd
                    JOIN media_items m ON m.id = fd.media_id
                    WHERE fd.person_id = ?
                      AND fd.assignment_source != 'user_ignored'
                      AND m.availability IN ('available', 'offline');
                    """,
                    (person_id,),
                ).fetchone()[0]
            )
            if active_faces > 0:
                raise ValueError(
                    "Cannot delete a person who still has photos; clear their name or hide them."
                )
            conn.execute("DELETE FROM people WHERE id = ?;", (person_id,))
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                ("people.deleted_empty", "person", person_id, json.dumps({}), now),
            )
            return True

    def purge_all_biometrics(
        self,
        *,
        biometric_store: BiometricStore,
        face_crops_dir: Path,
    ) -> dict[str, int]:
        """Permanently wipe encrypted biometric data, face records, & crops (keeps photos)."""
        now = _utc_now_iso()
        biometric_store.purge()

        crops_deleted = 0
        if face_crops_dir.is_dir():
            for crop_file in face_crops_dir.glob("*.webp"):
                try:
                    crop_file.unlink(missing_ok=True)
                    crops_deleted += 1
                except OSError:
                    pass

        with self._db.transaction() as conn:
            faces_deleted = int(
                conn.execute("SELECT COUNT(*) FROM face_detections;").fetchone()[0]
            )
            people_deleted = int(conn.execute("SELECT COUNT(*) FROM people;").fetchone()[0])
            conn.execute("DELETE FROM face_constraints;")
            conn.execute("DELETE FROM face_detections;")
            conn.execute("DELETE FROM people;")
            conn.execute(
                """
                UPDATE media_pipeline_state
                SET face_state = 'pending', face_model_ver = NULL, updated_at = ?;
                """,
                (now,),
            )
            conn.execute("UPDATE media_fts SET people_text = '';")
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    "biometrics.purged",
                    "system",
                    None,
                    json.dumps(
                        {
                            "faces_deleted": faces_deleted,
                            "people_deleted": people_deleted,
                            "crops_deleted": crops_deleted,
                        }
                    ),
                    now,
                ),
            )

        return {
            "faces_deleted": faces_deleted,
            "people_deleted": people_deleted,
            "crops_deleted": crops_deleted,
        }

    # --- Memories & Auto-Collections (Milestone 5) ---

    def list_memories(
        self,
        *,
        include_dismissed: bool = False,
        memory_type: str | None = None,
    ) -> list[MemoryRecord]:
        where = ["1 = 1"]
        params: list[object] = []
        if not include_dismissed:
            where.append("mem.is_dismissed = 0")
        if memory_type in ("on_this_day", "yearly", "trip", "event", "person"):
            where.append("mem.memory_type = ?")
            params.append(memory_type)

        with self._db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT mem.id, mem.memory_type, mem.title, mem.subtitle,
                       mem.start_date, mem.end_date, mem.cover_media_id,
                       mem.is_user_edited, mem.is_dismissed,
                       mem.created_at, mem.updated_at,
                       COUNT(m.id) AS item_count
                FROM memories mem
                LEFT JOIN memory_items mi
                    ON mi.memory_id = mem.id AND mi.is_removed = 0
                LEFT JOIN media_items m
                    ON m.id = mi.media_id
                   AND m.availability IN ('available', 'offline')
                   AND m.is_hidden = 0
                WHERE {' AND '.join(where)}
                GROUP BY mem.id
                HAVING COUNT(m.id) > 0
                ORDER BY
                    CASE mem.memory_type
                        WHEN 'on_this_day' THEN 0
                        WHEN 'trip' THEN 1
                        WHEN 'person' THEN 2
                        WHEN 'event' THEN 3
                        ELSE 4
                    END ASC,
                    mem.end_date DESC,
                    mem.updated_at DESC;
                """,
                params,
            ).fetchall()

        return [
            MemoryRecord(
                id=str(r["id"]),
                memory_type=str(r["memory_type"]),
                title=str(r["title"]),
                subtitle=str(r["subtitle"]) if r["subtitle"] else None,
                start_date=str(r["start_date"]) if r["start_date"] else None,
                end_date=str(r["end_date"]) if r["end_date"] else None,
                cover_media_id=str(r["cover_media_id"]) if r["cover_media_id"] else None,
                is_user_edited=bool(r["is_user_edited"]),
                is_dismissed=bool(r["is_dismissed"]),
                item_count=int(r["item_count"]),
                created_at=str(r["created_at"]),
                updated_at=str(r["updated_at"]),
            )
            for r in rows
        ]

    def get_memory_detail(self, memory_id: str) -> MemoryDetailRecord | None:
        all_mems = self.list_memories(include_dismissed=True)
        memory = next((m for m in all_mems if m.id == memory_id), None)
        if memory is None:
            return None

        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.source_id, s.name AS source_name, s.status AS source_status,
                       m.relative_path, m.file_name, m.extension, m.media_type,
                       m.size_bytes, m.width, m.height, m.duration_ms,
                       m.captured_at_utc, m.date_source,
                       m.geo_country, m.geo_state, m.geo_city, m.thumbhash,
                       (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                       (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                       (m.video_sprite_relpath IS NOT NULL) AS has_video_sprite,
                       m.video_sprite_frames,
                       m.is_favorite, m.is_hidden, m.availability,
                       m.live_photo_group_id, m.motion_type
                FROM memory_items mi
                JOIN media_items m ON m.id = mi.media_id
                JOIN sources s ON s.id = m.source_id
                WHERE mi.memory_id = ?
                  AND mi.is_removed = 0
                  AND m.is_live_companion = 0
                  AND m.availability IN ('available', 'offline')
                  AND m.is_hidden = 0
                ORDER BY m.captured_at_utc ASC, mi.rank_score DESC;
                """,
                (memory_id,),
            ).fetchall()

        return MemoryDetailRecord(
            memory=memory,
            items=[_row_to_grid_item(r) for r in rows],
        )

    def update_memory(self, memory_id: str, updates: dict[str, Any]) -> MemoryRecord | None:
        now = _utc_now_iso()
        set_parts: list[str] = []
        params: list[object] = []
        content_edited = False

        if "title" in updates and updates["title"]:
            set_parts.append("title = ?")
            params.append(str(updates["title"]).strip())
            content_edited = True
        if "subtitle" in updates:
            raw_sub = updates["subtitle"]
            set_parts.append("subtitle = ?")
            params.append(str(raw_sub).strip() if raw_sub else None)
            content_edited = True
        if "start_date" in updates:
            set_parts.append("start_date = ?")
            params.append(updates["start_date"] or None)
            content_edited = True
        if "end_date" in updates:
            set_parts.append("end_date = ?")
            params.append(updates["end_date"] or None)
            content_edited = True
        if "cover_media_id" in updates:
            set_parts.append("cover_media_id = ?")
            params.append(updates["cover_media_id"] or None)
            content_edited = True
        if "is_dismissed" in updates:
            set_parts.append("is_dismissed = ?")
            params.append(1 if updates["is_dismissed"] else 0)

        if not set_parts:
            return next(
                (m for m in self.list_memories(include_dismissed=True) if m.id == memory_id),
                None,
            )

        if content_edited:
            set_parts.append("is_user_edited = 1")
        set_parts.append("updated_at = ?")
        params.append(now)
        params.append(memory_id)

        with self._db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE memories SET {', '.join(set_parts)} WHERE id = ?;",
                params,
            )
            if cursor.rowcount == 0:
                return None

        return next(
            (m for m in self.list_memories(include_dismissed=True) if m.id == memory_id),
            None,
        )

    def remove_item_from_memory(self, memory_id: str, media_id: str) -> bool:
        """Non-destructively exclude one item from a Memory (originals stay untouched)."""
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE memory_items
                SET is_removed = 1
                WHERE memory_id = ? AND media_id = ?;
                """,
                (memory_id, media_id),
            )
            if cursor.rowcount == 0:
                return False

            mem_row = conn.execute(
                "SELECT cover_media_id FROM memories WHERE id = ?;", (memory_id,)
            ).fetchone()
            next_cover = None
            if mem_row and str(mem_row["cover_media_id"] or "") == media_id:
                best = conn.execute(
                    """
                    SELECT mi.media_id FROM memory_items mi
                    JOIN media_items m ON m.id = mi.media_id
                    WHERE mi.memory_id = ? AND mi.is_removed = 0
                      AND m.availability IN ('available', 'offline')
                    ORDER BY mi.rank_score DESC
                    LIMIT 1;
                    """,
                    (memory_id,),
                ).fetchone()
                next_cover = str(best["media_id"]) if best else None
                conn.execute(
                    """
                    UPDATE memories
                    SET cover_media_id = ?, is_user_edited = 1, updated_at = ?
                    WHERE id = ?;
                    """,
                    (next_cover, now, memory_id),
                )
            else:
                conn.execute(
                    "UPDATE memories SET is_user_edited = 1, updated_at = ? WHERE id = ?;",
                    (now, memory_id),
                )
        return True

    def update_video_sprite(self, media_id: str, relpath: str, frame_count: int) -> None:
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE media_items
                SET video_sprite_relpath = ?, video_sprite_frames = ?, updated_at = ?
                WHERE id = ?;
                """,
                (relpath, frame_count, now, media_id),
            )

    def update_motion_video_relpath(self, media_id: str, relpath: str) -> None:
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE media_items SET motion_video_relpath = ?, updated_at = ? WHERE id = ?;",
                (relpath, now, media_id),
            )

    def resolve_companion_video_path(self, ref: MediaFileRef) -> Path | None:
        """Resolve the paired companion .MOV path for an Apple Live Photo."""
        if not ref.live_photo_group_id:
            return None
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT id FROM media_items
                WHERE live_photo_group_id = ? AND id != ? AND is_live_companion = 1
                  AND availability = 'available'
                LIMIT 1;
                """,
                (ref.live_photo_group_id, ref.id),
            ).fetchone()
        if row is None:
            return None
        comp_ref = self.get_media_file_ref(str(row["id"]))
        if comp_ref is None:
            return None
        return self.resolve_original_path(comp_ref)

    # --- File Access & Audit ---

    def get_media_file_ref(self, media_id: str) -> MediaFileRef | None:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT m.id, m.source_id, s.root_path AS source_root_path,
                       s.volume_guid AS source_volume_guid, m.relative_path,
                       m.file_name, m.media_type, m.availability,
                       m.thumb_sm_relpath, m.thumb_md_relpath,
                       m.duration_ms, m.video_sprite_relpath, m.video_sprite_frames,
                       m.live_photo_group_id, m.motion_type, m.motion_offset_bytes,
                       m.motion_length_bytes, m.motion_video_relpath
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                WHERE m.id = ?;
                """,
                (media_id,),
            ).fetchone()
        if row is None:
            return None
        raw_motion = str(row["motion_type"]) if row["motion_type"] else None
        return MediaFileRef(
            id=str(row["id"]),
            source_id=str(row["source_id"]),
            source_root_path=str(row["source_root_path"]),
            source_volume_guid=(
                str(row["source_volume_guid"]) if row["source_volume_guid"] else None
            ),
            relative_path=str(row["relative_path"]),
            file_name=str(row["file_name"]),
            media_type=str(row["media_type"]),
            availability=str(row["availability"]),
            thumb_sm_relpath=str(row["thumb_sm_relpath"]) if row["thumb_sm_relpath"] else None,
            thumb_md_relpath=str(row["thumb_md_relpath"]) if row["thumb_md_relpath"] else None,
            duration_ms=int(row["duration_ms"]) if row["duration_ms"] is not None else None,
            video_sprite_relpath=(
                str(row["video_sprite_relpath"]) if row["video_sprite_relpath"] else None
            ),
            video_sprite_frames=(
                int(row["video_sprite_frames"])
                if row["video_sprite_frames"] is not None
                else None
            ),
            live_photo_group_id=(
                str(row["live_photo_group_id"]) if row["live_photo_group_id"] else None
            ),
            motion_type=raw_motion if raw_motion in ("apple_live", "android_motion") else None,
            motion_offset_bytes=(
                int(row["motion_offset_bytes"])
                if row["motion_offset_bytes"] is not None
                else None
            ),
            motion_length_bytes=(
                int(row["motion_length_bytes"])
                if row["motion_length_bytes"] is not None
                else None
            ),
            motion_video_relpath=(
                str(row["motion_video_relpath"]) if row["motion_video_relpath"] else None
            ),
        )

    def update_thumbnail_paths(
        self,
        *,
        media_id: str,
        sm_relpath: str | None,
        md_relpath: str | None,
        thumbhash: str | None,
        blur_score: float | None,
        phash: str | None = None,
        status: str,
        error: str | None,
    ) -> None:
        now = _utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE media_items
                SET thumb_sm_relpath = COALESCE(?, thumb_sm_relpath),
                    thumb_md_relpath = COALESCE(?, thumb_md_relpath),
                    thumbhash = COALESCE(?, thumbhash),
                    blur_score = COALESCE(?, blur_score),
                    phash = COALESCE(?, phash),
                    updated_at = ?
                WHERE id = ?;
                """,
                (sm_relpath, md_relpath, thumbhash, blur_score, phash, now, media_id),
            )
            conn.execute(
                """
                UPDATE media_pipeline_state
                SET thumb_state = ?,
                    phash_state = CASE WHEN ? IS NOT NULL THEN 'done' ELSE phash_state END,
                    last_error = ?,
                    updated_at = ?
                WHERE media_id = ?;
                """,
                (status, phash, error, now, media_id),
            )

    def resolve_original_path(self, ref: MediaFileRef) -> Path | None:
        """Resolve an original media path safely inside its registered source folder."""
        root = Path(ref.source_root_path)
        if not root.exists():
            return None
        candidate = (root / Path(ref.relative_path)).resolve()
        root_resolved = root.resolve()
        if root_resolved not in candidate.parents and candidate != root_resolved:
            return None
        return candidate if candidate.is_file() else None

    def log_audit_event(
        self,
        *,
        action: str,
        target_type: str,
        target_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (
                    action,
                    target_type,
                    target_id,
                    json.dumps(details or {}),
                    _utc_now_iso(),
                ),
            )
