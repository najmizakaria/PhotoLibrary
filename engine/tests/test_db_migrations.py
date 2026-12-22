"""Tests for SQLite WAL pragmas, migrations, FTS5, and catalog repository."""

from __future__ import annotations

from pathlib import Path

from photolibrary_engine.db import (
    CURRENT_SCHEMA_VERSION,
    CatalogRepository,
    DatabaseManager,
    run_migrations,
)


def test_migrations_create_core_tables_and_fts5(tmp_path: Path) -> None:
    db_path = tmp_path / "Database" / "photolibrary.db"
    db = DatabaseManager(db_path)

    with db.connection() as conn:
        version_first = run_migrations(conn)
        version_second = run_migrations(conn)  # Idempotency check

        assert version_first == CURRENT_SCHEMA_VERSION
        assert version_second == CURRENT_SCHEMA_VERSION

        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(journal_mode).lower() == "wal"
        assert int(foreign_keys) == 1

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view');"
            ).fetchall()
        }
        expected_tables = {
            "sources",
            "media_items",
            "media_exif",
            "media_pipeline_state",
            "albums",
            "album_items",
            "people",
            "face_detections",
            "face_constraints",
            "video_keyframes",
            "memories",
            "memory_items",
            "duplicate_groups",
            "duplicate_group_items",
            "audit_log",
            "media_fts",
        }
        assert expected_tables.issubset(tables)

        # Verify FTS5 virtual table works with diacritic-insensitive unicode61 search
        conn.execute(
            """
            INSERT INTO media_fts (
                media_id, file_name, user_caption, geo_text, people_text, album_text, ocr_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                "m1",
                "IMG_001.jpg",
                "Sunset by the beach",
                "Malaysia Terengganu Kuala Terengganu",
                "Najmi",
                "Beach Vacation",
                "",
            ),
        )
        matched = conn.execute(
            "SELECT media_id FROM media_fts WHERE media_fts MATCH 'Terengganu';"
        ).fetchall()
        assert [row[0] for row in matched] == ["m1"]


def test_source_registry_crud_and_audit_log(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "photolibrary.db")
    with db.connection() as conn:
        run_migrations(conn)

    repo = CatalogRepository(db)
    created = repo.create_source(
        name="Device1",
        source_type="managed",
        root_path=str(tmp_path / "Originals" / "Device1"),
        volume_guid=r"\\?\Volume{11111111-2222-3333-4444-555555555555}\\",
        volume_label="DATA_HDD",
    )
    assert created.name == "Device1"

    sources = repo.list_sources()
    assert len(sources) == 1
    assert sources[0].id == created.id

    stats = repo.get_stats()
    assert stats.sources_count == 1
    assert stats.media_count == 0

    assert repo.delete_source(created.id) is True
    assert repo.delete_source(created.id) is False

    with db.connection() as conn:
        audit_actions = [
            row[0]
            for row in conn.execute("SELECT action FROM audit_log ORDER BY id ASC;").fetchall()
        ]
    assert audit_actions == ["source.registered", "source.unregistered"]
