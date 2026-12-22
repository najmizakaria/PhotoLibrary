"""Exact (SHA-256) and near-duplicate (64-bit dHash) detection and best-shot ranking."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from ..db.connection import DatabaseManager
from ..media.thumbnailer import compute_dhash


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def hamming_distance_hex(hash_a: str, hash_b: str) -> int:
    """Return Hamming bit distance between two 64-bit hex perceptual hashes."""
    return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()


@dataclass(frozen=True)
class DuplicateScanSummary:
    exact_groups: int
    near_groups: int
    total_open_groups: int
    dismissed_preserved: int
    phashes_backfilled: int


def _quality_rank_key(row: dict[str, object]) -> tuple[int, float, int, int]:
    """Score items in a duplicate group to recommend the best original copy to keep."""
    width = int(row.get("width") or 0)
    height = int(row.get("height") or 0)
    pixels = width * height
    blur = float(row.get("blur_score") or 0.0)
    size_bytes = int(row.get("size_bytes") or 0)
    date_source = str(row.get("date_source") or "mtime")
    exif_bonus = 2 if date_source in ("exif", "video", "user_override") else 1
    return (pixels, blur, size_bytes, exif_bonus)


def _backfill_missing_phashes(db: DatabaseManager, thumbnails_dir: Path) -> int:
    """Compute missing 64-bit dHashes from cached thumbnails (read-only, super fast)."""
    with db.connection() as conn:
        rows = conn.execute(
            """
            SELECT id, thumb_sm_relpath
            FROM media_items
            WHERE media_type = 'photo'
              AND phash IS NULL
              AND thumb_sm_relpath IS NOT NULL
              AND availability IN ('available', 'offline');
            """
        ).fetchall()

    updates: list[tuple[str, str, str]] = []
    now = _utc_now()
    for row in rows:
        rel = str(row["thumb_sm_relpath"])
        thumb_path = thumbnails_dir / rel
        if not thumb_path.is_file():
            continue
        try:
            with Image.open(thumb_path) as img:
                phash = compute_dhash(img.convert("RGB"))
            updates.append((phash, now, str(row["id"])))
        except Exception:
            continue

    if updates:
        with db.transaction() as conn:
            conn.executemany(
                "UPDATE media_items SET phash = ?, updated_at = ? WHERE id = ?;",
                updates,
            )
            conn.executemany(
                "UPDATE media_pipeline_state SET phash_state = 'done', updated_at = ? "
                "WHERE media_id = ?;",
                [(now, mid) for _, _, mid in updates],
            )
    return len(updates)


def scan_duplicates(
    db: DatabaseManager,
    thumbnails_dir: Path,
    *,
    max_hamming: int = 8,
) -> DuplicateScanSummary:
    """Detect exact SHA-256 duplicates and visually similar near-duplicates without deleting."""
    backfilled = _backfill_missing_phashes(db, thumbnails_dir)
    now = _utc_now()

    with db.connection() as conn:
        # Preserve dismissed group signatures so dismissed pairs never reappear
        dismissed_rows = conn.execute(
            """
            SELECT g.id, g.match_type, i.media_id
            FROM duplicate_groups g
            JOIN duplicate_group_items i ON i.group_id = g.id
            WHERE g.status = 'dismissed';
            """
        ).fetchall()

        dismissed_by_group: dict[str, tuple[str, set[str]]] = {}
        for row in dismissed_rows:
            gid = str(row["id"])
            mtype = str(row["match_type"])
            dismissed_by_group.setdefault(gid, (mtype, set()))[1].add(str(row["media_id"]))

        dismissed_sigs: set[tuple[str, frozenset[str]]] = {
            (mtype, frozenset(mids))
            for mtype, mids in dismissed_by_group.values()
            if len(mids) >= 2
        }

        all_media_rows = conn.execute(
            """
            SELECT id, media_type, content_hash, phash, width, height,
                   size_bytes, blur_score, date_source
            FROM media_items
            WHERE availability IN ('available', 'offline') AND is_hidden = 0;
            """
        ).fetchall()

    media_by_id: dict[str, dict[str, object]] = {str(r["id"]): dict(r) for r in all_media_rows}

    # 1. Exact duplicate groups via SHA-256 content_hash
    by_sha: dict[str, list[str]] = {}
    for mid, row in media_by_id.items():
        sha = row.get("content_hash")
        if sha:
            by_sha.setdefault(str(sha), []).append(mid)

    exact_clusters: list[list[tuple[str, float]]] = []
    exact_member_ids: set[str] = set()
    for mids in by_sha.values():
        if len(mids) >= 2:
            sig = ("exact", frozenset(mids))
            exact_member_ids.update(mids)
            if sig in dismissed_sigs:
                continue
            exact_clusters.append([(mid, 1.0) for mid in mids])

    # 2. Near-duplicate groups via 64-bit dHash Hamming distance (photos only)
    # Keep at most one representative per exact SHA group to avoid duplicating exact clusters
    photo_candidates: list[tuple[str, int]] = []
    seen_sha_rep: set[str] = set()
    for mid, row in media_by_id.items():
        if row["media_type"] != "photo" or not row.get("phash"):
            continue
        sha = str(row.get("content_hash") or mid)
        if sha in seen_sha_rep:
            continue
        seen_sha_rep.add(sha)
        try:
            photo_candidates.append((mid, int(str(row["phash"]), 16)))
        except ValueError:
            continue

    # Union-Find for near-duplicate connected components
    parent: dict[str, str] = {mid: mid for mid, _ in photo_candidates}
    best_sim: dict[str, float] = {mid: 1.0 for mid, _ in photo_candidates}

    def _find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    count = len(photo_candidates)
    for i in range(count):
        mid_a, bits_a = photo_candidates[i]
        for j in range(i + 1, count):
            mid_b, bits_b = photo_candidates[j]
            dist = (bits_a ^ bits_b).bit_count()
            if dist <= max_hamming:
                sim = round(1.0 - (dist / 64.0), 3)
                _union(mid_a, mid_b)
                best_sim[mid_a] = min(best_sim[mid_a], sim)
                best_sim[mid_b] = min(best_sim[mid_b], sim)

    near_components: dict[str, list[str]] = {}
    for mid, _ in photo_candidates:
        near_components.setdefault(_find(mid), []).append(mid)

    near_clusters: list[list[tuple[str, float]]] = []
    for mids in near_components.values():
        if len(mids) >= 2:
            sig = ("near", frozenset(mids))
            if sig in dismissed_sigs:
                continue
            near_clusters.append([(mid, best_sim[mid]) for mid in mids])

    # Replace only 'open' groups atomically; dismissed & resolved records remain untouched
    with db.transaction() as conn:
        conn.execute("DELETE FROM duplicate_groups WHERE status = 'open';")

        for match_type, clusters in (("exact", exact_clusters), ("near", near_clusters)):
            for cluster in clusters:
                group_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO duplicate_groups (id, match_type, status, created_at, updated_at)
                    VALUES (?, ?, 'open', ?, ?);
                    """,
                    (group_id, match_type, now, now),
                )
                ranked = sorted(
                    cluster,
                    key=lambda pair: _quality_rank_key(media_by_id[pair[0]]),
                    reverse=True,
                )
                best_id = ranked[0][0]
                conn.executemany(
                    """
                    INSERT INTO duplicate_group_items (
                        group_id, media_id, similarity_score, is_recommended_keep
                    )
                    VALUES (?, ?, ?, ?);
                    """,
                    [
                        (group_id, mid, sim, 1 if mid == best_id else 0)
                        for mid, sim in ranked
                    ],
                )

    return DuplicateScanSummary(
        exact_groups=len(exact_clusters),
        near_groups=len(near_clusters),
        total_open_groups=len(exact_clusters) + len(near_clusters),
        dismissed_preserved=len(dismissed_sigs),
        phashes_backfilled=backfilled,
    )
