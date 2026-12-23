"""Automated online SQLite backup snapshots, verified restore, and portable JSON curation."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import UserSettings
from ..db.connection import DatabaseManager
from ..db.migrations import run_migrations

CURATION_EXPORT_SCHEMA = "photolibrary-curation-v1"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class BackupSnapshotInfo:
    filename: str
    path: str
    size_bytes: int
    sha256: str | None
    created_at: str
    reason: str
    media_count: int | None = None
    albums_count: int | None = None
    people_count: int | None = None


def create_online_backup(
    db: DatabaseManager,
    backups_dir: Path,
    *,
    reason: str = "manual",
    keep_count: int = 10,
) -> BackupSnapshotInfo:
    """Create a crash-safe compressed SQLite online snapshot without locking out readers."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%d_%H%M%S_%f")[:20]
    safe_reason = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in reason)[:24]
    filename = f"photolibrary_{stamp}_{safe_reason}.db.gz"
    dest_path = backups_dir / filename
    meta_path = backups_dir / f"{filename[:-6]}.meta.json"

    with tempfile.TemporaryDirectory(prefix="pl_backup_") as td:
        raw_copy = Path(td) / "snapshot.db"
        with db.connection() as src_conn:
            media_count = int(
                src_conn.execute(
                    "SELECT COUNT(*) FROM media_items "
                    "WHERE availability IN ('available', 'offline');"
                ).fetchone()[0]
            )
            albums_count = int(src_conn.execute("SELECT COUNT(*) FROM albums;").fetchone()[0])
            people_count = int(src_conn.execute("SELECT COUNT(*) FROM people;").fetchone()[0])

            dst_conn = sqlite3.connect(str(raw_copy))
            try:
                src_conn.backup(dst_conn, pages=256)
            finally:
                dst_conn.close()

        # Verify integrity of the backup copy before compressing
        verify_conn = sqlite3.connect(str(raw_copy))
        try:
            chk = verify_conn.execute("PRAGMA integrity_check;").fetchone()
            if not chk or str(chk[0]).lower() != "ok":
                raise RuntimeError(f"Backup integrity verification failed: {chk}")
        finally:
            verify_conn.close()

        tmp_gz = dest_path.with_suffix(".gz.tmp")
        with raw_copy.open("rb") as f_in, gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out, length=1024 * 1024)
        tmp_gz.replace(dest_path)

    digest = _sha256_file(dest_path)
    size_bytes = dest_path.stat().st_size
    created_iso = now.isoformat()
    meta_payload = {
        "filename": filename,
        "sha256": digest,
        "size_bytes": size_bytes,
        "created_at": created_iso,
        "reason": reason,
        "media_count": media_count,
        "albums_count": albums_count,
        "people_count": people_count,
    }
    meta_tmp = meta_path.with_suffix(".json.tmp")
    meta_tmp.write_text(json.dumps(meta_payload, indent=2) + "\n", encoding="utf-8")
    meta_tmp.replace(meta_path)

    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('backup.created', 'database', ?, ?, ?);
            """,
            (filename, json.dumps({"reason": reason, "size_bytes": size_bytes}), created_iso),
        )

    _prune_old_backups(backups_dir, keep_count=keep_count)

    return BackupSnapshotInfo(
        filename=filename,
        path=str(dest_path),
        size_bytes=size_bytes,
        sha256=digest,
        created_at=created_iso,
        reason=reason,
        media_count=media_count,
        albums_count=albums_count,
        people_count=people_count,
    )


def _prune_old_backups(backups_dir: Path, *, keep_count: int) -> None:
    if keep_count <= 0 or not backups_dir.is_dir():
        return
    snapshots = sorted(
        backups_dir.glob("photolibrary_*.db.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in snapshots[keep_count:]:
        stale.unlink(missing_ok=True)
        meta = backups_dir / f"{stale.name[:-6]}.meta.json"
        meta.unlink(missing_ok=True)


def list_backups(backups_dir: Path) -> list[BackupSnapshotInfo]:
    """List local compressed SQLite snapshots sorted newest first."""
    if not backups_dir.is_dir():
        return []

    results: list[BackupSnapshotInfo] = []
    for gz_path in sorted(
        backups_dir.glob("photolibrary_*.db.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        meta_path = backups_dir / f"{gz_path.name[:-6]}.meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        stat = gz_path.stat()
        results.append(
            BackupSnapshotInfo(
                filename=gz_path.name,
                path=str(gz_path),
                size_bytes=int(stat.st_size),
                sha256=str(meta["sha256"]) if meta.get("sha256") else None,
                created_at=str(
                    meta.get("created_at")
                    or datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat()
                ),
                reason=str(meta.get("reason") or "manual"),
                media_count=(
                    int(meta["media_count"]) if meta.get("media_count") is not None else None
                ),
                albums_count=(
                    int(meta["albums_count"]) if meta.get("albums_count") is not None else None
                ),
                people_count=(
                    int(meta["people_count"]) if meta.get("people_count") is not None else None
                ),
            )
        )
    return results


def maybe_create_daily_backup(
    db: DatabaseManager,
    backups_dir: Path,
    *,
    min_age_hours: float = 24.0,
) -> BackupSnapshotInfo | None:
    """Create an automatic daily startup backup if library is non-empty and last backup is stale."""
    with db.connection() as conn:
        media_count = int(conn.execute("SELECT COUNT(*) FROM media_items;").fetchone()[0])
    if media_count == 0:
        return None

    existing = list_backups(backups_dir)
    if existing:
        try:
            newest_dt = datetime.fromisoformat(existing[0].created_at)
            age_hours = (datetime.now(UTC) - newest_dt).total_seconds() / 3600.0
            if age_hours < min_age_hours:
                return None
        except ValueError:
            pass
    return create_online_backup(db, backups_dir, reason="auto_daily")


def restore_backup(
    db: DatabaseManager,
    backups_dir: Path,
    filename: str,
) -> dict[str, object]:
    """Safely verify and restore a compressed backup snapshot (auto-creates safety snapshot)."""
    if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".db.gz"):
        raise ValueError("Invalid backup filename.")

    backup_path = (backups_dir / filename).resolve()
    if not backup_path.is_file() or backup_path.parent != backups_dir.resolve():
        raise FileNotFoundError(f"Backup snapshot '{filename}' not found.")

    # Verify sidecar SHA-256 if present
    meta_path = backups_dir / f"{filename[:-6]}.meta.json"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        expected_sha = meta.get("sha256")
        if expected_sha and _sha256_file(backup_path) != expected_sha:
            raise ValueError("Backup checksum mismatch — file may be corrupted.")

    with tempfile.TemporaryDirectory(prefix="pl_restore_") as td:
        candidate_db = Path(td) / "restored.db"
        with gzip.open(backup_path, "rb") as f_in, candidate_db.open("wb") as f_out:
            shutil.copyfileobj(f_in, f_out, length=1024 * 1024)

        # Verify SQLite integrity before touching the live DB
        chk_conn = sqlite3.connect(str(candidate_db))
        try:
            chk = chk_conn.execute("PRAGMA integrity_check;").fetchone()
            if not chk or str(chk[0]).lower() != "ok":
                raise ValueError(f"Backup SQLite integrity check failed: {chk}")
        finally:
            chk_conn.close()

        # Take an automatic pre-restore safety snapshot of the current DB
        safety = create_online_backup(db, backups_dir, reason="pre_restore", keep_count=12)

        # Flush live WAL and atomically copy restored content using SQLite online backup API
        # (safe on Windows even while SQLite handles exist!)
        src_conn = sqlite3.connect(str(candidate_db))
        try:
            with db.connection() as live_conn:
                src_conn.backup(live_conn, pages=256)
                schema_ver = run_migrations(live_conn)
        finally:
            src_conn.close()

    now = _utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('backup.restored', 'database', ?, ?, ?);
            """,
            (filename, json.dumps({"safety_backup": safety.filename}), now),
        )
        media_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM media_items WHERE availability IN ('available', 'offline');"
            ).fetchone()[0]
        )
        albums_count = int(conn.execute("SELECT COUNT(*) FROM albums;").fetchone()[0])
        people_count = int(conn.execute("SELECT COUNT(*) FROM people;").fetchone()[0])

    return {
        "restored_from": filename,
        "safety_backup": safety.filename,
        "schema_version": schema_ver,
        "media_count": media_count,
        "albums_count": albums_count,
        "people_count": people_count,
    }


def export_curation_json(db: DatabaseManager, settings: UserSettings) -> dict[str, Any]:
    """Export all human curation (albums, favorites, captions, overrides, people, memories)."""
    with db.connection() as conn:
        media_overrides = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.name AS source_name, m.relative_path, m.content_hash,
                       m.is_favorite, m.is_hidden, m.user_caption,
                       m.captured_at_utc, m.date_source,
                       m.geo_country, m.geo_state, m.geo_city, m.geo_locality
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                WHERE m.is_favorite = 1
                   OR m.is_hidden = 1
                   OR m.user_caption IS NOT NULL
                   OR m.date_source = 'user_override';
                """
            ).fetchall()
        ]

        albums_out: list[dict[str, Any]] = []
        for alb in conn.execute(
            """
            SELECT id, title, description, album_type, smart_filter_json, created_at
            FROM albums
            ORDER BY created_at ASC;
            """
        ).fetchall():
            item_refs = [
                {
                    "source_name": str(r["source_name"]),
                    "relative_path": str(r["relative_path"]),
                    "content_hash": str(r["content_hash"]) if r["content_hash"] else None,
                }
                for r in conn.execute(
                    """
                    SELECT s.name AS source_name, m.relative_path, m.content_hash
                    FROM album_items ai
                    JOIN media_items m ON m.id = ai.media_id
                    JOIN sources s ON s.id = m.source_id
                    WHERE ai.album_id = ?;
                    """,
                    (alb["id"],),
                ).fetchall()
            ]
            albums_out.append(
                {
                    "title": str(alb["title"]),
                    "description": str(alb["description"]) if alb["description"] else None,
                    "album_type": str(alb["album_type"]),
                    "smart_filter": (
                        json.loads(str(alb["smart_filter_json"]))
                        if alb["smart_filter_json"]
                        else None
                    ),
                    "items": item_refs,
                }
            )

        people_out = [
            {
                "display_name": str(r["display_name"]) if r["display_name"] else None,
                "is_self": bool(r["is_self"]),
                "is_hidden": bool(r["is_hidden"]),
            }
            for r in conn.execute(
                """
                SELECT display_name, is_self, is_hidden FROM people
                WHERE display_name IS NOT NULL OR is_self = 1 OR is_hidden = 1;
                """
            ).fetchall()
        ]

        memories_out: list[dict[str, Any]] = []
        for mem in conn.execute(
            """
            SELECT id, memory_type, title, subtitle, start_date, end_date,
                   is_user_edited, is_dismissed, source_key
            FROM memories
            WHERE is_user_edited = 1 OR is_dismissed = 1;
            """
        ).fetchall():
            removed_refs = [
                {
                    "source_name": str(r["source_name"]),
                    "relative_path": str(r["relative_path"]),
                }
                for r in conn.execute(
                    """
                    SELECT s.name AS source_name, m.relative_path
                    FROM memory_items mi
                    JOIN media_items m ON m.id = mi.media_id
                    JOIN sources s ON s.id = m.source_id
                    WHERE mi.memory_id = ? AND mi.is_removed = 1;
                    """,
                    (mem["id"],),
                ).fetchall()
            ]
            memories_out.append(
                {
                    "source_key": str(mem["source_key"]) if mem["source_key"] else None,
                    "memory_type": str(mem["memory_type"]),
                    "title": str(mem["title"]),
                    "subtitle": str(mem["subtitle"]) if mem["subtitle"] else None,
                    "start_date": str(mem["start_date"]) if mem["start_date"] else None,
                    "end_date": str(mem["end_date"]) if mem["end_date"] else None,
                    "is_user_edited": bool(mem["is_user_edited"]),
                    "is_dismissed": bool(mem["is_dismissed"]),
                    "removed_items": removed_refs,
                }
            )

    return {
        "schema": CURATION_EXPORT_SCHEMA,
        "exported_at": _utc_now(),
        "settings": settings.model_dump(mode="json"),
        "media_overrides": media_overrides,
        "albums": albums_out,
        "people": people_out,
        "memories": memories_out,
    }


def import_curation_json(db: DatabaseManager, payload: dict[str, Any]) -> dict[str, int]:
    """Import portable curation JSON into the current catalog (matches by path or content_hash)."""
    if payload.get("schema") != CURATION_EXPORT_SCHEMA:
        raise ValueError(f"Unsupported curation export schema: {payload.get('schema')!r}")

    now = _utc_now()
    media_updated = 0
    albums_imported = 0
    album_links_added = 0
    memories_updated = 0

    with db.transaction() as conn:
        # Build lookup maps for fast portable resolution
        by_path: dict[tuple[str, str], str] = {}
        by_hash: dict[str, str] = {}
        for r in conn.execute(
            """
            SELECT m.id, s.name AS source_name, m.relative_path, m.content_hash
            FROM media_items m
            JOIN sources s ON s.id = m.source_id;
            """
        ).fetchall():
            mid = str(r["id"])
            by_path[(str(r["source_name"]), str(r["relative_path"]))] = mid
            if r["content_hash"]:
                by_hash[str(r["content_hash"])] = mid

        def _resolve_mid(entry: dict[str, Any]) -> str | None:
            key = (str(entry.get("source_name") or ""), str(entry.get("relative_path") or ""))
            if key in by_path:
                return by_path[key]
            ch = entry.get("content_hash")
            if ch and str(ch) in by_hash:
                return by_hash[str(ch)]
            return None

        # 1. Restore media overrides (favorites, hidden, captions, date/geo overrides)
        for ov in payload.get("media_overrides") or []:
            mid = _resolve_mid(ov)
            if mid is None:
                continue
            conn.execute(
                """
                UPDATE media_items
                SET is_favorite = ?, is_hidden = ?,
                    user_caption = COALESCE(?, user_caption),
                    geo_country = COALESCE(?, geo_country),
                    geo_state = COALESCE(?, geo_state),
                    geo_city = COALESCE(?, geo_city),
                    geo_locality = COALESCE(?, geo_locality),
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    1 if ov.get("is_favorite") else 0,
                    1 if ov.get("is_hidden") else 0,
                    ov.get("user_caption"),
                    ov.get("geo_country"),
                    ov.get("geo_state"),
                    ov.get("geo_city"),
                    ov.get("geo_locality"),
                    now,
                    mid,
                ),
            )
            if ov.get("date_source") == "user_override" and ov.get("captured_at_utc"):
                conn.execute(
                    """
                    UPDATE media_items
                    SET captured_at_utc = ?, date_source = 'user_override', updated_at = ?
                    WHERE id = ?;
                    """,
                    (str(ov["captured_at_utc"]), now, mid),
                )
            if ov.get("user_caption"):
                conn.execute(
                    "UPDATE media_fts SET user_caption = ? WHERE media_id = ?;",
                    (str(ov["user_caption"]), mid),
                )
            media_updated += 1

        # 2. Restore Virtual Manual & Smart Albums
        import uuid

        for alb in payload.get("albums") or []:
            title = str(alb.get("title") or "").strip()
            if not title:
                continue
            atype = str(alb.get("album_type") or "manual")
            existing = conn.execute(
                "SELECT id FROM albums WHERE title = ? AND album_type = ?;",
                (title, atype),
            ).fetchone()
            if existing is not None:
                alb_id = str(existing["id"])
            else:
                alb_id = str(uuid.uuid4())
                smart_json = (
                    json.dumps(alb["smart_filter"])
                    if atype == "smart" and alb.get("smart_filter") is not None
                    else None
                )
                conn.execute(
                    """
                    INSERT INTO albums (
                        id, title, description, album_type, smart_filter_json,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (alb_id, title, alb.get("description"), atype, smart_json, now, now),
                )
                albums_imported += 1

            if atype == "manual":
                for item_ref in alb.get("items") or []:
                    mid = _resolve_mid(item_ref)
                    if mid is None:
                        continue
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO album_items (album_id, media_id, added_at)
                        VALUES (?, ?, ?);
                        """,
                        (alb_id, mid, now),
                    )
                    if cur.rowcount > 0:
                        album_links_added += 1

        # 3. Restore edited / dismissed memories by source_key
        for mem in payload.get("memories") or []:
            skey = mem.get("source_key")
            if not skey:
                continue
            existing = conn.execute(
                "SELECT id FROM memories WHERE source_key = ?;", (str(skey),)
            ).fetchone()
            if existing is not None:
                mem_id = str(existing["id"])
                conn.execute(
                    """
                    UPDATE memories
                    SET title = ?, subtitle = ?, start_date = ?, end_date = ?,
                        is_user_edited = ?, is_dismissed = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (
                        str(mem.get("title") or "Memory"),
                        mem.get("subtitle"),
                        mem.get("start_date"),
                        mem.get("end_date"),
                        1 if mem.get("is_user_edited") else 0,
                        1 if mem.get("is_dismissed") else 0,
                        now,
                        mem_id,
                    ),
                )
                memories_updated += 1

        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('curation.imported', 'database', NULL, ?, ?);
            """,
            (
                json.dumps(
                    {
                        "media_updated": media_updated,
                        "albums_imported": albums_imported,
                        "album_links_added": album_links_added,
                        "memories_updated": memories_updated,
                    }
                ),
                now,
            ),
        )

    return {
        "media_updated": media_updated,
        "albums_imported": albums_imported,
        "album_links_added": album_links_added,
        "memories_updated": memories_updated,
    }
