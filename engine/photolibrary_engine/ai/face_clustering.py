"""Human-in-the-loop face clustering enforcing permanent MUST_LINK and CANNOT_LINK locks."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from ..db.connection import DatabaseManager
from .biometric_store import BiometricStore


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class ClusteringSummary:
    faces_considered: int
    assigned_to_existing: int
    new_people_created: int
    total_people: int


def refresh_people_fts_for_media(
    conn: sqlite3.Connection,
    media_ids: list[str] | None = None,
) -> None:
    """Synchronize `media_fts.people_text` with current named person assignments."""
    if media_ids is not None:
        unique_ids = list(dict.fromkeys(media_ids))
        if not unique_ids:
            return
        placeholders = ",".join("?" for _ in unique_ids)
        rows = conn.execute(
            f"""
            SELECT m.id AS media_id,
                   GROUP_CONCAT(DISTINCT p.display_name) AS names
            FROM media_items m
            LEFT JOIN face_detections fd
                ON fd.media_id = m.id AND fd.assignment_source != 'user_ignored'
            LEFT JOIN people p
                ON p.id = fd.person_id AND p.display_name IS NOT NULL AND p.is_hidden = 0
            WHERE m.id IN ({placeholders})
            GROUP BY m.id;
            """,
            unique_ids,
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT m.id AS media_id,
                   GROUP_CONCAT(DISTINCT p.display_name) AS names
            FROM media_items m
            LEFT JOIN face_detections fd
                ON fd.media_id = m.id AND fd.assignment_source != 'user_ignored'
            LEFT JOIN people p
                ON p.id = fd.person_id AND p.display_name IS NOT NULL AND p.is_hidden = 0
            GROUP BY m.id;
            """
        ).fetchall()

    updates = [
        (str(r["names"] or "").replace(",", " "), str(r["media_id"]))
        for r in rows
    ]
    if updates:
        conn.executemany("UPDATE media_fts SET people_text = ? WHERE media_id = ?;", updates)


def _normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-12 else vec


def cluster_faces(
    db: DatabaseManager,
    biometric_store: BiometricStore,
    *,
    sim_threshold: float = 0.58,
    min_quality: float = 25.0,
    min_confidence: float = 0.72,
    sibling_margin: float = 0.04,
    rebuild_auto: bool = False,
) -> ClusteringSummary:
    """Cluster detected faces conservatively with sibling-safe guards and permanent user locks.

    Guarantees:
    - `user_confirmed` faces stay locked to their assigned person.
    - `user_ignored` faces are never re-clustered into active people.
    - `cannot_link` pairs in `face_constraints` are NEVER placed in the same person.
    - `must_link` pairs are kept together unless contradicted by a locked person split.
    - Low-confidence / blurry faces cannot act as bridge faces merging lookalike siblings.
    - When `rebuild_auto=True`, unconfirmed auto-assigned faces are freshly re-clustered under
      strict sibling-safe rules while preserving all named/self identities and user locks.
    """
    all_vecs = biometric_store.get_all()
    if not all_vecs:
        return ClusteringSummary(0, 0, 0, 0)

    with db.connection() as conn:
        face_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT fd.id, fd.media_id, fd.det_confidence, fd.quality_score,
                       fd.person_id, fd.assignment_source, fd.embedding_ref
                FROM face_detections fd
                JOIN media_items m ON m.id = fd.media_id
                WHERE fd.assignment_source != 'user_ignored'
                  AND m.availability IN ('available', 'offline');
                """
            ).fetchall()
        ]
        people_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, display_name, is_self, is_hidden, cover_face_id FROM people;"
            ).fetchall()
        ]
        constraint_rows = conn.execute(
            "SELECT face_id_a, face_id_b, constraint_type FROM face_constraints;"
        ).fetchall()

    cannot_link: dict[str, set[str]] = {}
    must_link_pairs: list[tuple[str, str]] = []
    for row in constraint_rows:
        fa = str(row["face_id_a"])
        fb = str(row["face_id_b"])
        ctype = str(row["constraint_type"])
        if ctype == "cannot_link":
            cannot_link.setdefault(fa, set()).add(fb)
            cannot_link.setdefault(fb, set()).add(fa)
        elif ctype == "must_link":
            must_link_pairs.append((fa, fb))

    protected_people: set[str] = {
        str(p["id"])
        for p in people_rows
        if p["display_name"] or p["is_self"] or p["is_hidden"]
    }

    # Gather vectors for valid faces
    face_by_id: dict[str, dict[str, object]] = {}
    vec_by_face: dict[str, np.ndarray] = {}
    for row in face_rows:
        fid = str(row["id"])
        ref = str(row["embedding_ref"] or "")
        vec = all_vecs.get(ref)
        if vec is None:
            continue
        face_by_id[fid] = row
        vec_by_face[fid] = _normalize(vec)

    if not face_by_id:
        return ClusteringSummary(0, 0, 0, len(people_rows))

    # 1. Fixed anchor sets per existing person
    person_members: dict[str, set[str]] = {}
    unassigned_ids: list[str] = []
    cover_by_person: dict[str, str] = {
        str(p["id"]): str(p["cover_face_id"])
        for p in people_rows
        if p["cover_face_id"]
    }

    for fid, row in face_by_id.items():
        pid = str(row["person_id"]) if row["person_id"] else None
        src = str(row["assignment_source"])
        if pid and src == "user_confirmed":
            person_members.setdefault(pid, set()).add(fid)
        elif pid and rebuild_auto:
            # In sibling-safe rebuild mode, always keep a protected (named/self) person's
            # cover face anchored so the identity stays locked to the face the user named;
            # release all other auto faces for strict sibling-safe re-clustering.
            if pid in protected_people and cover_by_person.get(pid) == fid:
                person_members.setdefault(pid, set()).add(fid)
            else:
                unassigned_ids.append(fid)
        elif pid and pid in protected_people:
            person_members.setdefault(pid, set()).add(fid)
        elif pid:
            # Keep existing auto-cluster member as anchor if it doesn't violate cannot_link
            existing_set = person_members.setdefault(pid, set())
            if not (cannot_link.get(fid, set()) & existing_set):
                existing_set.add(fid)
            else:
                unassigned_ids.append(fid)
        else:
            unassigned_ids.append(fid)

    def _has_cannot_link(group_a: set[str], group_b: set[str]) -> bool:
        for fid in group_a:
            blocked = cannot_link.get(fid)
            if blocked and (blocked & group_b):
                return True
        return False

    # Pull any unassigned face directly into an anchored person if bound by a permanent MUST_LINK
    assignments: dict[str, str] = {}
    if must_link_pairs and unassigned_ids:
        face_to_anchored_pid: dict[str, str] = {
            fid: pid for pid, members in person_members.items() for fid in members
        }
        must_link_adj: dict[str, set[str]] = {}
        for fa, fb in must_link_pairs:
            must_link_adj.setdefault(fa, set()).add(fb)
            must_link_adj.setdefault(fb, set()).add(fa)

        remaining_unassigned: list[str] = []
        changed = True
        current_pool = list(unassigned_ids)
        while changed:
            changed = False
            remaining_unassigned = []
            for fid in current_pool:
                linked_pid: str | None = None
                for neighbor in must_link_adj.get(fid, ()):
                    cand_pid = face_to_anchored_pid.get(neighbor)
                    if cand_pid and not _has_cannot_link({fid}, person_members[cand_pid]):
                        linked_pid = cand_pid
                        break
                if linked_pid is not None:
                    person_members[linked_pid].add(fid)
                    face_to_anchored_pid[fid] = linked_pid
                    assignments[fid] = linked_pid
                    changed = True
                else:
                    remaining_unassigned.append(fid)
            current_pool = remaining_unassigned
        unassigned_ids = current_pool

    def _is_clear_face(fid: str) -> bool:
        row = face_by_id[fid]
        quality = float(row.get("quality_score") or 0.0)
        conf = float(row.get("det_confidence") or 0.0)
        return quality >= min_quality and conf >= min_confidence

    # Compute centroids for existing anchored people
    person_centroids: dict[str, np.ndarray] = {}
    for pid, members in person_members.items():
        if members:
            mat = np.stack([vec_by_face[m] for m in members], axis=0)
            person_centroids[pid] = _normalize(mat.mean(axis=0))

    # 2. Match unassigned faces to existing people (CANNOT_LINK, clarity & sibling margin)
    assigned_existing = 0
    still_unassigned: list[str] = []

    # Sort clearest, highest-confidence faces first so centroids stay sharp & drift-free
    unassigned_ids.sort(
        key=lambda fid: (
            float(face_by_id[fid].get("det_confidence") or 0.0),
            float(face_by_id[fid].get("quality_score") or 0.0),
        ),
        reverse=True,
    )

    for fid in unassigned_ids:
        clear_face = _is_clear_face(fid)
        required_sim = sim_threshold if clear_face else min(0.75, sim_threshold + 0.06)

        fvec = vec_by_face[fid]
        best_pid: str | None = None
        best_sim = -1.0
        second_sim = -1.0
        for pid, centroid in person_centroids.items():
            if _has_cannot_link({fid}, person_members[pid]):
                continue
            sim = float(np.dot(fvec, centroid))
            if sim > best_sim:
                second_sim = best_sim
                best_sim = sim
                best_pid = pid
            elif sim > second_sim:
                second_sim = sim

        # Sibling ambiguity guard: if two people match closely, avoid contaminating either cluster
        ambiguous_sibling = (
            second_sim >= sim_threshold
            and (best_sim - second_sim) < sibling_margin
            and best_sim < 0.66
        )

        if best_pid is not None and best_sim >= required_sim and not ambiguous_sibling:
            person_members[best_pid].add(fid)
            assignments[fid] = best_pid
            assigned_existing += 1
            if clear_face:
                mat = np.stack([vec_by_face[m] for m in person_members[best_pid]], axis=0)
                person_centroids[best_pid] = _normalize(mat.mean(axis=0))
        else:
            still_unassigned.append(fid)

    # 3. Constrained average-link clustering for remaining unassigned faces
    new_people_clusters: list[set[str]] = []
    if still_unassigned:
        n = len(still_unassigned)
        idx_of = {fid: idx for idx, fid in enumerate(still_unassigned)}
        parent = list(range(n))
        clusters: dict[int, set[str]] = {i: {still_unassigned[i]} for i in range(n)}
        centroids: dict[int, np.ndarray] = {
            i: vec_by_face[still_unassigned[i]] for i in range(n)
        }

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _merge(ra: int, rb: int) -> None:
            parent[rb] = ra
            clusters[ra] |= clusters[rb]
            del clusters[rb]
            mat_c = np.stack([vec_by_face[m] for m in clusters[ra]], axis=0)
            centroids[ra] = _normalize(mat_c.mean(axis=0))
            del centroids[rb]

        # Enforce MUST_LINK pairs first
        for fa, fb in must_link_pairs:
            if fa in idx_of and fb in idx_of:
                ra, rb = _find(idx_of[fa]), _find(idx_of[fb])
                if ra != rb and not _has_cannot_link(clusters[ra], clusters[rb]):
                    _merge(ra, rb)

        # Pairwise cosine similarity matrix (fast vectorized NumPy)
        mat = np.stack([vec_by_face[fid] for fid in still_unassigned], axis=0)
        sim_matrix = mat @ mat.T
        rows_i, cols_j = np.where(np.triu(sim_matrix, k=1) >= sim_threshold)
        pair_sims = sim_matrix[rows_i, cols_j]
        order = np.argsort(pair_sims)[::-1]

        coherence_floor = max(0.50, sim_threshold - 0.03)
        for idx in order:
            i = int(rows_i[idx])
            j = int(cols_j[idx])
            fid_i = still_unassigned[i]
            fid_j = still_unassigned[j]
            # Prevent blurry, side-angle, or occluded faces from bridging two siblings together
            if not (_is_clear_face(fid_i) and _is_clear_face(fid_j)):
                continue

            ra, rb = _find(i), _find(j)
            if ra == rb:
                continue
            if _has_cannot_link(clusters[ra], clusters[rb]):
                continue
            # Strict centroid coherence prevents single-link chaining drift between siblings
            if float(np.dot(centroids[ra], centroids[rb])) < coherence_floor:
                continue
            _merge(ra, rb)

        new_people_clusters = list(clusters.values())

    # 4. Persist new people, face assignments, cover faces & FTS5 people_text atomically
    now = _utc_now()
    new_people_created = 0

    with db.transaction() as conn:
        for cluster_faces_set in new_people_clusters:
            new_pid = str(uuid.uuid4())
            best_cover = max(
                cluster_faces_set,
                key=lambda fid: float(face_by_id[fid]["det_confidence"])
                * min(300.0, float(face_by_id[fid].get("quality_score") or 10.0) + 1.0),
            )
            conn.execute(
                """
                INSERT INTO people (id, display_name, is_self, is_hidden, cover_face_id,
                                    created_at, updated_at)
                VALUES (?, NULL, 0, 0, ?, ?, ?);
                """,
                (new_pid, best_cover, now, now),
            )
            new_people_created += 1
            for fid in cluster_faces_set:
                assignments[fid] = new_pid

        if assignments:
            conn.executemany(
                """
                UPDATE face_detections
                SET person_id = ?, cluster_id = ?, updated_at = ?
                WHERE id = ? AND assignment_source = 'auto';
                """,
                [(pid, pid, now, fid) for fid, pid in assignments.items()],
            )

        # Ensure every person has a valid cover_face_id
        all_people = conn.execute("SELECT id, cover_face_id FROM people;").fetchall()
        for prow in all_people:
            pid = str(prow["id"])
            cover_id = str(prow["cover_face_id"]) if prow["cover_face_id"] else None
            valid_cover = None
            if cover_id:
                chk = conn.execute(
                    """
                    SELECT id FROM face_detections
                    WHERE id = ? AND person_id = ? AND assignment_source != 'user_ignored';
                    """,
                    (cover_id, pid),
                ).fetchone()
                valid_cover = str(chk["id"]) if chk else None
            if valid_cover is None:
                best_row = conn.execute(
                    """
                    SELECT id FROM face_detections
                    WHERE person_id = ? AND assignment_source != 'user_ignored'
                    ORDER BY (det_confidence * MIN(300.0, COALESCE(quality_score, 10.0) + 1.0)) DESC
                    LIMIT 1;
                    """,
                    (pid,),
                ).fetchone()
                if best_row is not None:
                    conn.execute(
                        "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?;",
                        (str(best_row["id"]), now, pid),
                    )

        # Clean up empty unnamed people rows
        conn.execute(
            """
            DELETE FROM people
            WHERE display_name IS NULL
              AND is_self = 0
              AND id NOT IN (
                  SELECT DISTINCT person_id FROM face_detections
                  WHERE person_id IS NOT NULL AND assignment_source != 'user_ignored'
              );
            """
        )
        refresh_people_fts_for_media(conn)
        total_people = int(conn.execute("SELECT COUNT(*) FROM people;").fetchone()[0])

    return ClusteringSummary(
        faces_considered=len(face_by_id),
        assigned_to_existing=assigned_existing,
        new_people_created=new_people_created,
        total_people=total_people,
    )
