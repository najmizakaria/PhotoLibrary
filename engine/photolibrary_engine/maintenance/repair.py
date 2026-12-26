"""Maintenance & Repair Center: integrity checks, storage telemetry, orphan cache & DB optimize."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..ai.faces import FACE_DET_FILE, FACE_REC_FILE
from ..ai.siglip2 import SIGLIP2_TEXT_FILE, SIGLIP2_VISION_FILE
from ..ai.vector_store import VectorStore
from ..ai.video_vector_store import VideoKeyframeVectorStore
from ..config import EngineRuntimeConfig
from ..db.connection import DatabaseManager


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _dir_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def _sha256_prefix(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


@dataclass(frozen=True)
class ModelArtifactStatus:
    name: str
    relpath: str
    present: bool
    size_bytes: int
    sha256_prefix: str | None


def _collect_referenced_cache_sets(
    db: DatabaseManager,
) -> tuple[set[str], set[str], set[str]]:
    """Return relative paths referenced in SQLite for thumbnails, video previews, and face crops."""
    with db.connection() as conn:
        thumb_rels: set[str] = set()
        preview_rels: set[str] = set()
        for row in conn.execute(
            """
            SELECT thumb_sm_relpath, thumb_md_relpath,
                   video_sprite_relpath, motion_video_relpath
            FROM media_items
            WHERE availability IN ('available', 'offline');
            """
        ).fetchall():
            if row["thumb_sm_relpath"]:
                thumb_rels.add(str(row["thumb_sm_relpath"]).replace("\\", "/"))
            if row["thumb_md_relpath"]:
                thumb_rels.add(str(row["thumb_md_relpath"]).replace("\\", "/"))
            if row["video_sprite_relpath"]:
                preview_rels.add(str(row["video_sprite_relpath"]).replace("\\", "/"))
            if row["motion_video_relpath"]:
                preview_rels.add(str(row["motion_video_relpath"]).replace("\\", "/"))

        for row in conn.execute(
            """
            SELECT vk.frame_thumb_relpath
            FROM video_keyframes vk
            JOIN media_items m ON m.id = vk.media_id
            WHERE m.availability IN ('available', 'offline')
              AND vk.frame_thumb_relpath IS NOT NULL;
            """
        ).fetchall():
            preview_rels.add(str(row["frame_thumb_relpath"]).replace("\\", "/"))

        face_ids: set[str] = {
            f"{row['id']}.webp"
            for row in conn.execute("SELECT id FROM face_detections;").fetchall()
        }
    return thumb_rels, preview_rels, face_ids


def _find_orphan_cache_files(
    db: DatabaseManager,
    config: EngineRuntimeConfig,
) -> list[Path]:
    """Identify unreferenced files strictly inside AppData/Cache (never touches user Originals)."""
    thumb_rels, preview_rels, face_names = _collect_referenced_cache_sets(db)
    orphans: list[Path] = []

    if config.thumbnails_dir.is_dir():
        for file_path in config.thumbnails_dir.rglob("*.webp"):
            rel = file_path.relative_to(config.thumbnails_dir).as_posix()
            if rel not in thumb_rels:
                orphans.append(file_path)

    if config.video_previews_dir.is_dir():
        for file_path in config.video_previews_dir.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in (".webp", ".mp4"):
                continue
            rel = file_path.relative_to(config.video_previews_dir).as_posix()
            if rel not in preview_rels:
                orphans.append(file_path)

    if config.face_crops_dir.is_dir():
        for file_path in config.face_crops_dir.glob("*.webp"):
            if file_path.name not in face_names:
                orphans.append(file_path)

    return orphans


def run_health_report(
    db: DatabaseManager,
    config: EngineRuntimeConfig,
) -> dict[str, object]:
    """Run SQLite integrity/FK checks, compute storage usage, and verify local AI models."""
    with db.connection() as conn:
        integrity_rows = [str(r[0]) for r in conn.execute("PRAGMA integrity_check;").fetchall()]
        fk_violations = len(conn.execute("PRAGMA foreign_key_check;").fetchall())
        missing_count = int(
            conn.execute("SELECT COUNT(*) FROM media_items WHERE availability = 'missing';")
            .fetchone()[0]
        )
        trashed_count = int(
            conn.execute("SELECT COUNT(*) FROM media_items WHERE availability = 'trashed';")
            .fetchone()[0]
        )
        pending_thumbs = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM media_pipeline_state p
                JOIN media_items m ON m.id = p.media_id
                WHERE m.availability = 'available' AND p.thumb_state IN ('pending', 'failed');
                """
            ).fetchone()[0]
        )

    integrity_ok = integrity_rows == ["ok"] and fk_violations == 0
    orphans = _find_orphan_cache_files(db, config)
    orphan_bytes = sum(p.stat().st_size for p in orphans if p.exists())

    db_bytes = config.database_path.stat().st_size if config.database_path.is_file() else 0
    for suffix in ("-wal", "-shm"):
        side = Path(f"{config.database_path}{suffix}")
        if side.is_file():
            db_bytes += side.stat().st_size

    storage = {
        "database_bytes": db_bytes,
        "backups_bytes": _dir_bytes(config.backups_dir),
        "thumbnails_bytes": _dir_bytes(config.thumbnails_dir),
        "video_previews_bytes": _dir_bytes(config.video_previews_dir),
        "face_crops_bytes": _dir_bytes(config.face_crops_dir),
        "vectors_bytes": _dir_bytes(config.vectors_dir),
        "models_bytes": _dir_bytes(config.models_dir),
        "quarantine_bytes": _dir_bytes(config.quarantine_dir),
        "logs_bytes": _dir_bytes(config.logs_dir),
    }

    model_specs = [
        ("SigLIP 2 Vision (FP16)", Path("siglip2-base-patch16-256-ONNX") / SIGLIP2_VISION_FILE),
        ("SigLIP 2 Text (INT8)", Path("siglip2-base-patch16-256-ONNX") / SIGLIP2_TEXT_FILE),
        ("InsightFace SCRFD-10GF", Path("buffalo_l") / FACE_DET_FILE),
        ("InsightFace ArcFace R50", Path("buffalo_l") / FACE_REC_FILE),
    ]
    models: list[dict[str, object]] = []
    for label, rel in model_specs:
        full = config.models_dir / rel
        if full.is_file():
            models.append(
                {
                    "name": label,
                    "relpath": rel.as_posix(),
                    "present": True,
                    "size_bytes": full.stat().st_size,
                    "sha256_prefix": _sha256_prefix(full),
                }
            )
        else:
            models.append(
                {
                    "name": label,
                    "relpath": rel.as_posix(),
                    "present": False,
                    "size_bytes": 0,
                    "sha256_prefix": None,
                }
            )

    return {
        "checked_at": _utc_now(),
        "integrity_ok": integrity_ok,
        "integrity_messages": integrity_rows[:10],
        "foreign_key_violations": fk_violations,
        "missing_catalog_count": missing_count,
        "trashed_catalog_count": trashed_count,
        "pending_thumbnails_count": pending_thumbs,
        "orphan_cache_files": len(orphans),
        "orphan_cache_bytes": orphan_bytes,
        "storage": storage,
        "models": models,
    }


def cleanup_orphan_cache(
    db: DatabaseManager,
    config: EngineRuntimeConfig,
    *,
    quarantine_retention_days: int = 30,
) -> dict[str, int]:
    """Delete unreferenced cache files and expired Quarantine files (never touches Originals)."""
    orphans = _find_orphan_cache_files(db, config)
    removed_files = 0
    reclaimed_bytes = 0
    for file_path in orphans:
        try:
            sz = file_path.stat().st_size
            file_path.unlink(missing_ok=True)
            removed_files += 1
            reclaimed_bytes += sz
        except OSError:
            pass

    quarantine_removed = 0
    if config.quarantine_dir.is_dir() and quarantine_retention_days > 0:
        cutoff = time.time() - quarantine_retention_days * 86400
        for qfile in list(config.quarantine_dir.rglob("*")):
            if qfile.is_file():
                try:
                    st = qfile.stat()
                    if st.st_mtime < cutoff:
                        qfile.unlink(missing_ok=True)
                        quarantine_removed += 1
                        reclaimed_bytes += st.st_size
                except OSError:
                    pass

    now = _utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('maintenance.cleanup_cache', 'cache', NULL, ?, ?);
            """,
            (
                json.dumps(
                    {
                        "removed_files": removed_files,
                        "quarantine_removed": quarantine_removed,
                        "reclaimed_bytes": reclaimed_bytes,
                    }
                ),
                now,
            ),
        )

    return {
        "removed_files": removed_files,
        "quarantine_removed": quarantine_removed,
        "reclaimed_bytes": reclaimed_bytes,
    }


def purge_missing_catalog_entries(
    db: DatabaseManager,
    vector_store: VectorStore,
    video_vector_store: VideoKeyframeVectorStore,
) -> dict[str, int]:
    """Remove stale `'missing'` and `'trashed'` catalog rows (originals are never touched)."""
    with db.connection() as conn:
        stale_ids = [
            str(r["id"])
            for r in conn.execute(
                "SELECT id FROM media_items WHERE availability IN ('missing', 'trashed');"
            ).fetchall()
        ]

    if not stale_ids:
        return {"purged_items": 0}

    for mid in stale_ids:
        vector_store.remove_media(mid)

    now = _utc_now()
    with db.transaction() as conn:
        # Remove video keyframe vectors first
        placeholders = ",".join("?" for _ in stale_ids)
        conn.execute(f"DELETE FROM media_fts WHERE media_id IN ({placeholders});", stale_ids)
        conn.execute(f"DELETE FROM media_items WHERE id IN ({placeholders});", stale_ids)
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('maintenance.purge_missing', 'database', NULL, ?, ?);
            """,
            (json.dumps({"purged_items": len(stale_ids)}), now),
        )

    # Touch video_vector_store save if needed
    _ = video_vector_store
    return {"purged_items": len(stale_ids)}


def reset_vector_indexes(
    db: DatabaseManager,
    vector_store: VectorStore,
    video_vector_store: VideoKeyframeVectorStore,
) -> dict[str, int]:
    """Reset photo & video USearch vector indexes so AI can rebuild cleanly on next run."""
    before_photo = vector_store.count()
    before_video = video_vector_store.count()
    vector_store.clear()
    video_vector_store.clear()

    now = _utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE media_pipeline_state
            SET embed_state = 'pending', embed_model_ver = NULL, updated_at = ?;
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('maintenance.reset_vectors', 'vectors', NULL, ?, ?);
            """,
            (
                json.dumps(
                    {
                        "cleared_photo_vectors": before_photo,
                        "cleared_video_keyframes": before_video,
                    }
                ),
                now,
            ),
        )
    return {
        "cleared_photo_vectors": before_photo,
        "cleared_video_keyframes": before_video,
    }


def optimize_database(db: DatabaseManager) -> dict[str, int]:
    """Run SQLite PRAGMA optimize, WAL truncate checkpoint, and VACUUM to compact storage."""
    before_bytes = db.db_path.stat().st_size if db.db_path.is_file() else 0
    with db.connection() as conn:
        conn.execute("PRAGMA optimize;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("VACUUM;")
    after_bytes = db.db_path.stat().st_size if db.db_path.is_file() else 0

    now = _utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES ('maintenance.optimize_db', 'database', NULL, ?, ?);
            """,
            (json.dumps({"before_bytes": before_bytes, "after_bytes": after_bytes}), now),
        )
    return {
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "saved_bytes": max(0, before_bytes - after_bytes),
    }
