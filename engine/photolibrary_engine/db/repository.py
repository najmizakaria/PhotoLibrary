"""SQLite catalog queries for sources, unified chronological gallery, EXIF details, and audit."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
    thumbhash: str | None
    has_thumb_sm: bool
    has_thumb_md: bool
    is_favorite: bool
    availability: str
    live_photo_group_id: str | None


@dataclass(frozen=True)
class MediaDetailRecord:
    item: MediaGridItem
    captured_tz_offset: str | None
    orientation: int
    gps_lat: float | None
    gps_lon: float | None
    geo_country: str | None
    geo_state: str | None
    geo_city: str | None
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


@dataclass(frozen=True)
class TimelineBucket:
    year_month: str
    count: int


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
                    "SELECT COUNT(*) FROM media_items WHERE availability != 'trashed';"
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

    def delete_source(self, source_id: str) -> bool:
        """Unregister a source record without touching any original files on disk."""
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

    def list_media(
        self,
        *,
        limit: int = 120,
        offset: int = 0,
        source_id: str | None = None,
        media_type: str | None = None,
        year_month: str | None = None,
        search: str | None = None,
        include_missing: bool = False,
    ) -> tuple[list[MediaGridItem], int]:
        """Return a page of unified chronological media across all sources plus total count."""
        where_clauses = ["m.is_hidden = 0"]
        params: list[object] = []

        if include_missing:
            where_clauses.append("m.availability IN ('available', 'offline', 'missing')")
        else:
            where_clauses.append("m.availability IN ('available', 'offline')")

        if source_id:
            where_clauses.append("m.source_id = ?")
            params.append(source_id)

        if media_type in ("photo", "video"):
            where_clauses.append("m.media_type = ?")
            params.append(media_type)

        if year_month and re.match(r"^\d{4}-\d{2}$", year_month):
            where_clauses.append("substr(m.captured_at_utc, 1, 7) = ?")
            params.append(year_month)

        fts_join = ""
        if search and search.strip():
            fts_query = _sanitize_fts_query(search)
            if fts_query:
                fts_join = "JOIN media_fts f ON f.media_id = m.id"
                where_clauses.append("media_fts MATCH ?")
                params.append(fts_query)

        where_sql = " AND ".join(where_clauses)

        with self._db.connection() as conn:
            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM media_items m
                    {fts_join}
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
                       m.captured_at_utc, m.date_source, m.thumbhash,
                       (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                       (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                       m.is_favorite, m.availability, m.live_photo_group_id
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                {fts_join}
                WHERE {where_sql}
                ORDER BY m.captured_at_utc DESC, m.id DESC
                LIMIT ? OFFSET ?;
                """,
                [*params, limit, offset],
            ).fetchall()

        items = [
            MediaGridItem(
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
                thumbhash=str(row["thumbhash"]) if row["thumbhash"] else None,
                has_thumb_sm=bool(row["has_thumb_sm"]),
                has_thumb_md=bool(row["has_thumb_md"]),
                is_favorite=bool(row["is_favorite"]),
                availability=str(row["availability"]),
                live_photo_group_id=(
                    str(row["live_photo_group_id"]) if row["live_photo_group_id"] else None
                ),
            )
            for row in rows
        ]
        return items, total

    def list_media_buckets(
        self,
        *,
        source_id: str | None = None,
        media_type: str | None = None,
    ) -> list[TimelineBucket]:
        """Return YYYY-MM item counts for fast timeline scrubbing."""
        where_clauses = [
            "is_hidden = 0",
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
                       m.is_favorite, m.availability, m.live_photo_group_id,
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

        grid_item = MediaGridItem(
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
            thumbhash=str(row["thumbhash"]) if row["thumbhash"] else None,
            has_thumb_sm=bool(row["has_thumb_sm"]),
            has_thumb_md=bool(row["has_thumb_md"]),
            is_favorite=bool(row["is_favorite"]),
            availability=str(row["availability"]),
            live_photo_group_id=(
                str(row["live_photo_group_id"]) if row["live_photo_group_id"] else None
            ),
        )
        return MediaDetailRecord(
            item=grid_item,
            captured_tz_offset=(
                str(row["captured_tz_offset"]) if row["captured_tz_offset"] else None
            ),
            orientation=int(row["orientation"] or 1),
            gps_lat=float(row["gps_lat"]) if row["gps_lat"] is not None else None,
            gps_lon=float(row["gps_lon"]) if row["gps_lon"] is not None else None,
            geo_country=str(row["geo_country"]) if row["geo_country"] else None,
            geo_state=str(row["geo_state"]) if row["geo_state"] else None,
            geo_city=str(row["geo_city"]) if row["geo_city"] else None,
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
        )

    def get_media_file_ref(self, media_id: str) -> MediaFileRef | None:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT m.id, m.source_id, s.root_path AS source_root_path,
                       s.volume_guid AS source_volume_guid, m.relative_path,
                       m.file_name, m.media_type, m.availability,
                       m.thumb_sm_relpath, m.thumb_md_relpath
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                WHERE m.id = ?;
                """,
                (media_id,),
            ).fetchone()
        if row is None:
            return None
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
        )

    def update_thumbnail_paths(
        self,
        *,
        media_id: str,
        sm_relpath: str | None,
        md_relpath: str | None,
        thumbhash: str | None,
        blur_score: float | None,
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
                    updated_at = ?
                WHERE id = ?;
                """,
                (sm_relpath, md_relpath, thumbhash, blur_score, now, media_id),
            )
            conn.execute(
                """
                UPDATE media_pipeline_state
                SET thumb_state = ?, last_error = ?, updated_at = ?
                WHERE media_id = ?;
                """,
                (status, error, now, media_id),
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
