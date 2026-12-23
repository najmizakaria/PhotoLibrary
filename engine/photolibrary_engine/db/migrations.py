"""Versioned forward-only SQLite schema migrations via `PRAGMA user_version`."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

CURRENT_SCHEMA_VERSION = 5

MIGRATION_V1_SQL = """
-- 1. Registered media sources (managed folders & linked external drives)
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL CHECK (source_type IN ('managed', 'external')),
    volume_guid TEXT,
    volume_label TEXT,
    root_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'online' CHECK (status IN ('online', 'offline', 'scanning')),
    last_scan_started_at TEXT,
    last_scan_completed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 2. Core unified media catalog (read-only originals referenced by source_id + relative_path)
CREATE TABLE IF NOT EXISTS media_items (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    relative_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    media_type TEXT NOT NULL CHECK (media_type IN ('photo', 'video')),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    mtime_ns INTEGER NOT NULL,
    fast_hash TEXT,
    content_hash TEXT,
    phash TEXT,
    width INTEGER,
    height INTEGER,
    orientation INTEGER DEFAULT 1,
    duration_ms INTEGER,
    captured_at_utc TEXT,
    captured_tz_offset TEXT,
    date_source TEXT NOT NULL DEFAULT 'mtime'
        CHECK (date_source IN ('exif', 'video', 'sidecar', 'filename', 'mtime', 'user_override')),
    gps_lat REAL,
    gps_lon REAL,
    geo_country TEXT,
    geo_state TEXT,
    geo_city TEXT,
    geo_locality TEXT,
    thumbhash TEXT,
    thumb_sm_relpath TEXT,
    thumb_md_relpath TEXT,
    video_sprite_relpath TEXT,
    aesthetic_score REAL,
    blur_score REAL,
    user_caption TEXT,
    ocr_text TEXT,
    is_favorite INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1)),
    is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
    availability TEXT NOT NULL DEFAULT 'available'
        CHECK (availability IN ('available', 'offline', 'missing', 'trashed')),
    live_photo_group_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_media_timeline
    ON media_items (availability, is_hidden, captured_at_utc DESC, id);
CREATE INDEX IF NOT EXISTS idx_media_content_hash
    ON media_items (content_hash) WHERE content_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_media_fast_hash
    ON media_items (fast_hash) WHERE fast_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_media_phash
    ON media_items (phash) WHERE phash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_media_geo
    ON media_items (geo_country, geo_state, geo_city);
CREATE INDEX IF NOT EXISTS idx_media_source_avail
    ON media_items (source_id, availability);
CREATE INDEX IF NOT EXISTS idx_media_favorite
    ON media_items (is_favorite, captured_at_utc DESC) WHERE is_favorite = 1;

-- 3. Extended EXIF / camera metadata
CREATE TABLE IF NOT EXISTS media_exif (
    media_id TEXT PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
    camera_make TEXT,
    camera_model TEXT,
    lens_model TEXT,
    iso INTEGER,
    aperture REAL,
    shutter_speed TEXT,
    focal_length REAL,
    video_codec TEXT,
    audio_codec TEXT,
    fps REAL,
    raw_json TEXT
);

-- 4. Per-stage background processing & model version tracking (enables resumability)
CREATE TABLE IF NOT EXISTS media_pipeline_state (
    media_id TEXT PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
    metadata_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (metadata_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    thumb_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (thumb_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    phash_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (phash_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    embed_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (embed_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    embed_model_ver TEXT,
    face_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (face_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    face_model_ver TEXT,
    ocr_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (ocr_state IN ('pending', 'running', 'done', 'failed', 'skipped')),
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pipeline_pending_thumb
    ON media_pipeline_state (thumb_state) WHERE thumb_state IN ('pending', 'failed');
CREATE INDEX IF NOT EXISTS idx_pipeline_pending_embed
    ON media_pipeline_state (embed_state) WHERE embed_state IN ('pending', 'failed');
CREATE INDEX IF NOT EXISTS idx_pipeline_pending_face
    ON media_pipeline_state (face_state) WHERE face_state IN ('pending', 'failed');

-- 5. Virtual Albums (manual and smart rule-based)
CREATE TABLE IF NOT EXISTS albums (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    album_type TEXT NOT NULL DEFAULT 'manual' CHECK (album_type IN ('manual', 'smart')),
    smart_filter_json TEXT,
    cover_media_id TEXT REFERENCES media_items(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS album_items (
    album_id TEXT NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    sort_order INTEGER,
    added_at TEXT NOT NULL,
    PRIMARY KEY (album_id, media_id)
);

CREATE INDEX IF NOT EXISTS idx_album_items_media ON album_items (media_id);

-- 6. People, Face Detections & Permanent Human-in-the-Loop Constraints
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    display_name TEXT,
    is_self INTEGER NOT NULL DEFAULT 0 CHECK (is_self IN (0, 1)),
    is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
    cover_face_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS face_detections (
    id TEXT PRIMARY KEY,
    media_id TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    bbox_x REAL NOT NULL,
    bbox_y REAL NOT NULL,
    bbox_w REAL NOT NULL,
    bbox_h REAL NOT NULL,
    det_confidence REAL NOT NULL,
    quality_score REAL,
    person_id TEXT REFERENCES people(id) ON DELETE SET NULL,
    cluster_id TEXT,
    assignment_source TEXT NOT NULL DEFAULT 'auto'
        CHECK (assignment_source IN ('auto', 'user_confirmed', 'user_ignored')),
    embedding_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_faces_media ON face_detections (media_id);
CREATE INDEX IF NOT EXISTS idx_faces_person ON face_detections (person_id);

CREATE TABLE IF NOT EXISTS face_constraints (
    id TEXT PRIMARY KEY,
    face_id_a TEXT NOT NULL REFERENCES face_detections(id) ON DELETE CASCADE,
    face_id_b TEXT NOT NULL REFERENCES face_detections(id) ON DELETE CASCADE,
    constraint_type TEXT NOT NULL CHECK (constraint_type IN ('must_link', 'cannot_link')),
    created_at TEXT NOT NULL,
    UNIQUE(face_id_a, face_id_b)
);

-- 7. Timestamped Video Keyframes (for M5 semantic & face video search)
CREATE TABLE IF NOT EXISTS video_keyframes (
    id TEXT PRIMARY KEY,
    media_id TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    timestamp_ms INTEGER NOT NULL CHECK (timestamp_ms >= 0),
    frame_thumb_relpath TEXT,
    vector_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_video_keyframes_media
    ON video_keyframes (media_id, timestamp_ms);

-- 8. Memories & Automatic Collections (editable, non-destructive)
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    memory_type TEXT NOT NULL
        CHECK (memory_type IN ('on_this_day', 'yearly', 'trip', 'event', 'person')),
    title TEXT NOT NULL,
    subtitle TEXT,
    start_date TEXT,
    end_date TEXT,
    cover_media_id TEXT REFERENCES media_items(id) ON DELETE SET NULL,
    is_user_edited INTEGER NOT NULL DEFAULT 0 CHECK (is_user_edited IN (0, 1)),
    is_dismissed INTEGER NOT NULL DEFAULT 0 CHECK (is_dismissed IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_items (
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    rank_score REAL DEFAULT 0.0,
    is_removed INTEGER NOT NULL DEFAULT 0 CHECK (is_removed IN (0, 1)),
    PRIMARY KEY (memory_id, media_id)
);

-- 9. Exact & Near-Duplicate Review Groups
CREATE TABLE IF NOT EXISTS duplicate_groups (
    id TEXT PRIMARY KEY,
    match_type TEXT NOT NULL CHECK (match_type IN ('exact', 'near')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'dismissed', 'resolved')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS duplicate_group_items (
    group_id TEXT NOT NULL REFERENCES duplicate_groups(id) ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    similarity_score REAL NOT NULL DEFAULT 1.0,
    is_recommended_keep INTEGER NOT NULL DEFAULT 0 CHECK (is_recommended_keep IN (0, 1)),
    PRIMARY KEY (group_id, media_id)
);

-- 10. Audit Log (records explicit destructive actions & maintenance operations)
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    details_json TEXT,
    created_at TEXT NOT NULL
);

-- 11. Full-Text Search (SQLite FTS5) over filenames, captions, offline geo, people, albums & OCR
CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(
    media_id UNINDEXED,
    file_name,
    user_caption,
    geo_text,
    people_text,
    album_text,
    ocr_text,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


MIGRATION_V2_SQL = """
-- Map stable UUID media_items.id to compact 64-bit integer keys inside USearch HNSW index
CREATE TABLE IF NOT EXISTS media_vectors (
    media_id TEXT PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
    vector_key INTEGER NOT NULL UNIQUE,
    model_ver TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_vectors_key ON media_vectors (vector_key);
"""


MIGRATION_V3_SQL = """
-- Milestone 5: deterministic auto-memory keys, video sprite frame count & keyframe vector lookup
ALTER TABLE memories ADD COLUMN source_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_source_key
    ON memories (source_key) WHERE source_key IS NOT NULL;

ALTER TABLE media_items ADD COLUMN video_sprite_frames INTEGER;

CREATE INDEX IF NOT EXISTS idx_video_keyframes_vector
    ON video_keyframes (vector_id) WHERE vector_id IS NOT NULL;
"""


MIGRATION_V4_SQL = """
-- Milestone 6: partial covering index for zero-sort O(log N) timeline pagination at 50k-200k scale
CREATE INDEX IF NOT EXISTS idx_media_active_timeline
    ON media_items (is_hidden, captured_at_utc DESC, id DESC)
    WHERE availability IN ('available', 'offline');
"""


MIGRATION_V5_SQL = """
-- Live Photos (Apple .HEIC/.JPG + .MOV) & Android/Samsung Motion Photos (embedded MP4)
ALTER TABLE media_items ADD COLUMN motion_type TEXT;
ALTER TABLE media_items ADD COLUMN motion_offset_bytes INTEGER;
ALTER TABLE media_items ADD COLUMN motion_length_bytes INTEGER;
ALTER TABLE media_items ADD COLUMN motion_video_relpath TEXT;
ALTER TABLE media_items ADD COLUMN is_live_companion INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_media_live_group
    ON media_items (live_photo_group_id) WHERE live_photo_group_id IS NOT NULL;

DROP INDEX IF EXISTS idx_media_active_timeline;
CREATE INDEX IF NOT EXISTS idx_media_active_timeline_v5
    ON media_items (is_hidden, is_live_companion, captured_at_utc DESC, id DESC)
    WHERE availability IN ('available', 'offline');
"""


def _apply_v1(conn: sqlite3.Connection) -> None:
    for statement in _split_sql_statements(MIGRATION_V1_SQL):
        conn.execute(statement)


def _apply_v2(conn: sqlite3.Connection) -> None:
    for statement in _split_sql_statements(MIGRATION_V2_SQL):
        conn.execute(statement)


def _apply_v3(conn: sqlite3.Connection) -> None:
    for statement in _split_sql_statements(MIGRATION_V3_SQL):
        conn.execute(statement)


def _apply_v4(conn: sqlite3.Connection) -> None:
    for statement in _split_sql_statements(MIGRATION_V4_SQL):
        conn.execute(statement)


def _apply_v5(conn: sqlite3.Connection) -> None:
    for statement in _split_sql_statements(MIGRATION_V5_SQL):
        conn.execute(statement)


def _split_sql_statements(script: str) -> list[str]:
    """Split a multi-statement SQL string safely while respecting comments."""
    statements: list[str] = []
    buffer: list[str] = []
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer.append(line)
        joined = "\n".join(buffer)
        if sqlite3.complete_statement(joined):
            statements.append(joined.strip())
            buffer.clear()
    if buffer:
        leftover = "\n".join(buffer).strip()
        if leftover:
            statements.append(leftover)
    return statements


MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (1, _apply_v1),
    (2, _apply_v2),
    (3, _apply_v3),
    (4, _apply_v4),
    (5, _apply_v5),
]


def get_schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version;").fetchone()
    return int(row[0]) if row else 0


def run_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending migrations atomically and return the resulting schema version."""
    current = get_schema_version(conn)
    for version, migration_fn in MIGRATIONS:
        if version > current:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                migration_fn(conn)
                conn.execute(f"PRAGMA user_version = {version};")
                conn.execute("COMMIT;")
                current = version
            except Exception:
                conn.execute("ROLLBACK;")
                raise
    return current
