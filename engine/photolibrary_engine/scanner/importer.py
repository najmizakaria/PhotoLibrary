"""Optional non-destructive Copy-In Import Wizard with SHA-256 deduplication & verification."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..db.connection import DatabaseManager
from ..media.metadata import extract_metadata
from .formats import IGNORED_DIR_NAMES, classify_media_type
from .hashing import compute_fast_hash, compute_sha256


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class ImportCandidate:
    source_path: Path
    file_name: str
    media_type: str
    size_bytes: int
    mtime_ns: int
    sha256: str


@dataclass(frozen=True)
class ImportPreview:
    import_dir: str
    total_found: int
    new_count: int
    duplicate_skipped_count: int
    total_new_bytes: int
    sample_new_files: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ImportExecutionResult:
    target_source_id: str
    target_source_name: str
    copied_count: int
    skipped_duplicates: int
    failed_count: int
    errors: list[str] = field(default_factory=list)


def _load_existing_hashes(db: DatabaseManager) -> tuple[set[tuple[int, str]], set[str]]:
    with db.connection() as conn:
        rows = conn.execute(
            """
            SELECT size_bytes, fast_hash, content_hash
            FROM media_items
            WHERE availability != 'trashed';
            """
        ).fetchall()
    fast_pairs: set[tuple[int, str]] = set()
    sha_set: set[str] = set()
    for row in rows:
        if row["fast_hash"]:
            fast_pairs.add((int(row["size_bytes"]), str(row["fast_hash"])))
        if row["content_hash"]:
            sha_set.add(str(row["content_hash"]))
    return fast_pairs, sha_set


def _scan_import_candidates(
    db: DatabaseManager,
    import_dir: Path,
) -> tuple[list[ImportCandidate], int]:
    if not import_dir.exists() or not import_dir.is_dir():
        raise FileNotFoundError(f"Import folder does not exist: {import_dir}")

    existing_fast, existing_sha = _load_existing_hashes(db)
    seen_in_batch: set[str] = set()
    new_candidates: list[ImportCandidate] = []
    skipped = 0

    for dirpath, dirnames, filenames in os.walk(str(import_dir)):
        dirnames[:] = [
            d for d in dirnames if not d.startswith(".") and d.lower() not in IGNORED_DIR_NAMES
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
                fast_h = compute_fast_hash(abs_path, size_bytes=st.st_size)
                sha = compute_sha256(abs_path)
            except OSError:
                continue

            if sha in existing_sha or sha in seen_in_batch:
                skipped += 1
                continue
            if (st.st_size, fast_h) in existing_fast and sha in existing_sha:
                skipped += 1
                continue

            seen_in_batch.add(sha)
            new_candidates.append(
                ImportCandidate(
                    source_path=abs_path,
                    file_name=filename,
                    media_type=media_type,
                    size_bytes=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    sha256=sha,
                )
            )

    return new_candidates, skipped


def preview_import(db: DatabaseManager, import_dir: Path) -> ImportPreview:
    """Inspect an external folder/SD card read-only and report new vs duplicate files."""
    candidates, skipped = _scan_import_candidates(db, import_dir)
    return ImportPreview(
        import_dir=str(import_dir),
        total_found=len(candidates) + skipped,
        new_count=len(candidates),
        duplicate_skipped_count=skipped,
        total_new_bytes=sum(c.size_bytes for c in candidates),
        sample_new_files=[c.file_name for c in candidates[:12]],
    )


def _unique_destination(dest_dir: Path, file_name: str) -> Path:
    candidate = dest_dir / file_name
    if not candidate.exists():
        return candidate
    stem = Path(file_name).stem
    suffix = Path(file_name).suffix
    counter = 1
    while True:
        alt = dest_dir / f"{stem}_{counter}{suffix}"
        if not alt.exists():
            return alt
        counter += 1


def execute_import(
    db: DatabaseManager,
    import_dir: Path,
    target_source_id: str,
) -> ImportExecutionResult:
    """Copy only new files into target source, verify SHA-256, and never alter import_dir."""
    with db.connection() as conn:
        row = conn.execute(
            "SELECT id, name, root_path FROM sources WHERE id = ?;",
            (target_source_id,),
        ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Target source '{target_source_id}' not found.")

    target_name = str(row["name"])
    target_root = Path(str(row["root_path"]))
    if not target_root.exists() or not target_root.is_dir():
        raise FileNotFoundError(
            f"Target source folder '{target_root}' is offline or does not exist."
        )

    candidates, skipped = _scan_import_candidates(db, import_dir)
    copied = 0
    errors: list[str] = []

    for item in candidates:
        try:
            meta = extract_metadata(item.source_path, item.media_type, item.mtime_ns)
            year = meta.captured_at_utc[:4] if len(meta.captured_at_utc) >= 4 else "Undated"
            ym = meta.captured_at_utc[:7] if len(meta.captured_at_utc) >= 7 else "Undated"
            dest_dir = target_root / year / ym
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = _unique_destination(dest_dir, item.file_name)

            shutil.copy2(item.source_path, dest_path)
            verified_sha = compute_sha256(dest_path)
            if verified_sha != item.sha256:
                dest_path.unlink(missing_ok=True)
                errors.append(f"{item.file_name}: SHA-256 verification mismatch after copy")
                continue
            copied += 1
        except Exception as exc:
            errors.append(f"{item.file_name}: {exc}")

    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (action, target_type, target_id, details_json, created_at)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                "import.completed",
                "source",
                target_source_id,
                json.dumps(
                    {
                        "import_dir": str(import_dir),
                        "copied_count": copied,
                        "skipped_duplicates": skipped,
                        "failed_count": len(errors),
                    }
                ),
                _utc_now(),
            ),
        )

    return ImportExecutionResult(
        target_source_id=target_source_id,
        target_source_name=target_name,
        copied_count=copied,
        skipped_duplicates=skipped,
        failed_count=len(errors),
        errors=errors,
    )
