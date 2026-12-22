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
    if mode == "quarantine":
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        quarantine_dest = quarantine_dir / f"{stamp}_{ref.source_id[:8]}" / Path(ref.relative_path)
        quarantine_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(original_path), str(quarantine_dest))
    else:
        send2trash(str(original_path))

    now = _utc_now()
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE media_items
            SET availability = 'trashed', updated_at = ?
            WHERE id = ?;
            """,
            (now, media_id),
        )
        conn.execute("DELETE FROM duplicate_group_items WHERE media_id = ?;", (media_id,))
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
