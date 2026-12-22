"""SQLite catalog queries for health stats, source registry, and audit logs."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .connection import DatabaseManager
from .migrations import get_schema_version


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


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


class CatalogRepository:
    """Data-access facade over SQLite catalog tables."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_stats(self) -> CatalogStats:
        with self._db.connection() as conn:
            schema_version = get_schema_version(conn)
            journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])
            sources_count = int(conn.execute("SELECT COUNT(*) FROM sources;").fetchone()[0])
            media_count = int(conn.execute("SELECT COUNT(*) FROM media_items;").fetchone()[0])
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
                SELECT id, name, source_type, volume_guid, volume_label, root_path,
                       status, last_scan_started_at, last_scan_completed_at,
                       created_at, updated_at
                FROM sources
                ORDER BY name COLLATE NOCASE ASC;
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
