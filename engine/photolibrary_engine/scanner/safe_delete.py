"""Safe non-irreversible deletion (Windows Recycle Bin or 30-day App Quarantine)."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from send2trash import send2trash

from ..db.connection import DatabaseManager
from ..db.repository import CatalogRepository

SafeDeleteMode = Literal["recycle_bin", "quarantine"]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class SafeDeleteResult:
    media_id: str
    mode: SafeDeleteMode
    original_path: str
    quarantine_path: str | None


def safe_delete_original(
    *,
    db: DatabaseManager,
    repository: CatalogRepository,
    media_id: str,
    mode: SafeDeleteMode,
    quarantine_dir: Path,
) -> SafeDeleteResult:
    """Send an explicitly confirmed original file to Recycle Bin or Quarantine (never unlink)."""
    ref = repository.get_media_file_ref(media_id)
    if ref is None:
        raise FileNotFoundError(f"Media item '{media_id}' not found.")

    original_path = repository.resolve_original_path(ref)
    if original_path is None or not original_path.is_file():
        raise FileNotFoundError(
            f"Original file for '{ref.file_name}' is unavailable or offline."
        )

    quarantine_dest: Path | None = None
    companion_id: str | None = None
    companion_path: Path | None = None
    if ref.motion_type == "apple_live" and ref.live_photo_group_id:
        with db.connection() as conn:
            comp_row = conn.execute(
                """
                SELECT id FROM media_items
                WHERE live_photo_group_id = ? AND id != ? AND is_live_companion = 1
                  AND availability != 'trashed'
                LIMIT 1;
                """,
                (ref.live_photo_group_id, media_id),
            ).fetchone()
        if comp_row is not None:
            companion_id = str(comp_row["id"])
            comp_ref = repository.get_media_file_ref(companion_id)
            if comp_ref is not None:
                companion_path = repository.resolve_original_path(comp_ref)

    def _move_or_trash(file_path: Path, rel_path: str) -> Path | None:
        if mode == "quarantine":
            stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            dest = quarantine_dir / f"{stamp}_{ref.source_id[:8]}" / Path(rel_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(file_path), str(dest))
            return dest
        send2trash(str(file_path))
        return None

    quarantine_dest = _move_or_trash(original_path, ref.relative_path)
    if companion_path is not None and companion_path.is_file() and companion_id is not None:
        comp_ref = repository.get_media_file_ref(companion_id)
        if comp_ref is not None:
            _move_or_trash(companion_path, comp_ref.relative_path)

    now = _utc_now()
    trashed_ids = [media_id, *([companion_id] if companion_id else [])]
    with db.transaction() as conn:
        for tid in trashed_ids:
            conn.execute(
                """
                UPDATE media_items
                SET availability = 'trashed', updated_at = ?
                WHERE id = ?;
                """,
                (now, tid),
            )
            conn.execute("DELETE FROM duplicate_group_items WHERE media_id = ?;", (tid,))
        # Auto-resolve any open duplicate group that now has <= 1 remaining member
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
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                "media.safe_deleted",
                "media_item",
                media_id,
                json.dumps(
                    {
                        "mode": mode,
                        "original_path": str(original_path),
                        "quarantine_path": str(quarantine_dest) if quarantine_dest else None,
                        "companion_path": str(companion_path) if companion_path else None,
                    }
                ),
                now,
            ),
        )

    return SafeDeleteResult(
        media_id=media_id,
        mode=mode,
        original_path=str(original_path),
        quarantine_path=str(quarantine_dest) if quarantine_dest else None,
    )
