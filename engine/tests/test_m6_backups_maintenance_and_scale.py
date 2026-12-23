"""Milestone 6 tests: online backups, restore, curation export/import, 50k scale & chaos tests."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from photolibrary_engine.db import CatalogRepository, DatabaseManager, run_migrations
from photolibrary_engine.maintenance import create_online_backup, restore_backup
from photolibrary_engine.scanner.sync import SyncEngine


def _seed_library(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    count: int = 3,
) -> tuple[str, Path, list[str]]:
    originals = tmp_path / "Originals" / "Device1"
    originals.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        Image.new("RGB", (320, 240), color=(40 + i * 35, 110, 180)).save(
            originals / f"IMG_2025050{i + 1}_100000.jpg",
            format="JPEG",
            quality=90,
        )

    src = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(originals)},
    )
    assert src.status_code == 201
    src_id = src.json()["id"]
    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources(source_id=src_id)
    items = client.get("/api/v1/media?limit=50", headers=auth_headers).json()["items"]
    return src_id, originals, [item["id"] for item in items]


def test_online_backup_restore_and_portable_curation_export_import(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    _, _, media_ids = _seed_library(client, auth_headers, tmp_path, count=3)

    # Create human curation: manual album, smart album, favorite + caption, named person
    alb = client.post(
        "/api/v1/albums",
        headers=auth_headers,
        json={"title": "Raya 2025", "album_type": "manual"},
    ).json()
    client.post(
        f"/api/v1/albums/{alb['id']}/items",
        headers=auth_headers,
        json={"media_ids": media_ids[:2]},
    )
    client.patch(
        f"/api/v1/media/{media_ids[0]}",
        headers=auth_headers,
        json={"is_favorite": True, "user_caption": "Family portrait at kampung"},
    )

    now = datetime.now(UTC).isoformat()
    person_id = str(uuid.uuid4())
    with client.app.state.db.transaction() as conn:
        conn.execute(
            "INSERT INTO people (id, display_name, is_self, is_hidden, created_at, updated_at) "
            "VALUES (?, 'Najmi', 1, 0, ?, ?);",
            (person_id, now, now),
        )

    # 1. Create compressed online SQLite snapshot
    snap_resp = client.post(
        "/api/v1/maintenance/backups",
        headers=auth_headers,
        json={"reason": "milestone6_test"},
    )
    assert snap_resp.status_code == 201
    snap = snap_resp.json()
    assert snap["filename"].endswith(".db.gz")
    assert snap["albums_count"] == 1
    assert snap["people_count"] == 1
    assert snap["sha256"] and len(snap["sha256"]) == 64

    # 2. Export portable curation JSON
    exp_resp = client.get("/api/v1/maintenance/export-curation", headers=auth_headers)
    assert exp_resp.status_code == 200
    curation_json = exp_resp.json()
    assert curation_json["schema"] == "photolibrary-curation-v1"
    assert len(curation_json["albums"]) == 1
    assert len(curation_json["media_overrides"]) >= 1
    assert any(p["display_name"] == "Najmi" for p in curation_json["people"])

    # 3. Simulate accidental deletion of album & person, then verify full DB restore
    client.delete(f"/api/v1/albums/{alb['id']}", headers=auth_headers)
    with client.app.state.db.transaction() as conn:
        conn.execute("DELETE FROM people;")
    assert client.get("/api/v1/albums", headers=auth_headers).json() == []

    # Restore without confirm=true must fail with 400
    bad_restore = client.post(
        "/api/v1/maintenance/backups/restore",
        headers=auth_headers,
        json={"filename": snap["filename"], "confirm": False},
    )
    assert bad_restore.status_code == 400

    ok_restore = client.post(
        "/api/v1/maintenance/backups/restore",
        headers=auth_headers,
        json={"filename": snap["filename"], "confirm": True},
    )
    assert ok_restore.status_code == 200
    assert ok_restore.json()["albums_count"] == 1
    assert ok_restore.json()["people_count"] == 1
    restored_albums = client.get("/api/v1/albums", headers=auth_headers).json()
    assert len(restored_albums) == 1
    assert restored_albums[0]["title"] == "Raya 2025"
    assert restored_albums[0]["item_count"] == 2

    # 4. Test portable curation JSON import after clearing albums & favorites
    client.delete(f"/api/v1/albums/{restored_albums[0]['id']}", headers=auth_headers)
    client.patch(
        f"/api/v1/media/{media_ids[0]}",
        headers=auth_headers,
        json={"is_favorite": False, "user_caption": ""},
    )
    imp_resp = client.post(
        "/api/v1/maintenance/import-curation",
        headers=auth_headers,
        json=curation_json,
    )
    assert imp_resp.status_code == 200
    assert imp_resp.json()["albums_imported"] == 1
    assert imp_resp.json()["album_links_added"] == 2
    assert imp_resp.json()["media_updated"] >= 1
    detail0 = client.get(f"/api/v1/media/{media_ids[0]}", headers=auth_headers).json()
    assert detail0["is_favorite"] is True
    assert detail0["user_caption"] == "Family portrait at kampung"


def test_maintenance_health_report_orphan_cleanup_purge_missing_and_optimize(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    src_id, originals, media_ids = _seed_library(client, auth_headers, tmp_path, count=3)

    # Plant fake orphan cache files in Thumbnails and FaceCrops
    orphan_thumb = client.app.state.config.thumbnails_dir / "ff" / "ee" / "orphan_sm.webp"
    orphan_thumb.parent.mkdir(parents=True, exist_ok=True)
    orphan_thumb.write_bytes(b"FAKEWEBP" * 64)

    orphan_crop = client.app.state.config.face_crops_dir / "dead-face.webp"
    orphan_crop.parent.mkdir(parents=True, exist_ok=True)
    orphan_crop.write_bytes(b"FAKECROP" * 32)

    # Delete 1 original manually & re-sync so it becomes 'missing'
    deleted_original = originals / "IMG_20250503_100000.jpg"
    deleted_original.unlink()
    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources(source_id=src_id)

    report = client.get("/api/v1/maintenance/health-report", headers=auth_headers).json()
    assert report["integrity_ok"] is True
    assert report["foreign_key_violations"] == 0
    assert report["missing_catalog_count"] == 1
    # At least our 2 planted orphans + the missing item's 2 old thumbnails
    assert report["orphan_cache_files"] >= 2

    # Clean orphan cache -> deletes planted orphans, preserves live thumbnails & remaining originals
    cleanup = client.post("/api/v1/maintenance/cleanup-cache", headers=auth_headers).json()
    assert cleanup["removed_files"] >= 2
    assert not orphan_thumb.exists()
    assert not orphan_crop.exists()
    assert (originals / "IMG_20250501_100000.jpg").is_file()

    # Purge missing catalog row
    purged = client.post("/api/v1/maintenance/purge-missing", headers=auth_headers).json()
    assert purged["purged_items"] == 1
    assert client.get("/api/v1/media", headers=auth_headers).json()["total"] == 2

    # Optimize & Vacuum DB
    opt = client.post("/api/v1/maintenance/optimize-db", headers=auth_headers).json()
    assert opt["after_bytes"] > 0


def test_50k_item_scale_timeline_query_and_backup_benchmark(tmp_path: Path) -> None:
    """Scale benchmark: 50,000 items across 3 sources must paginate fast and back up cleanly."""
    db = DatabaseManager(tmp_path / "Database" / "scale_50k.db")
    with db.connection() as conn:
        run_migrations(conn)

    repo = CatalogRepository(db)
    src_ids = [
        repo.create_source(
            name=f"Device{i}",
            source_type="managed",
            root_path=str(tmp_path / f"Device{i}"),
        ).id
        for i in range(1, 4)
    ]

    now = datetime.now(UTC).isoformat()
    total_rows = 50_000
    rows_media: list[tuple[object, ...]] = []
    for i in range(total_rows):
        mid = f"m-{i:06d}"
        sid = src_ids[i % 3]
        yr = 2020 + ((i // 12) % 6)
        mon = 1 + (i % 12)
        day = 1 + (i % 28)
        iso = f"{yr:04d}-{mon:02d}-{day:02d}T12:00:00+00:00"
        state = ("Terengganu", "Selangor", "Sabah", "Pahang")[i % 4]
        rows_media.append(
            (
                mid,
                sid,
                f"DCIM/IMG_{i:06d}.jpg",
                f"IMG_{i:06d}.jpg",
                ".jpg",
                "photo",
                2_000_000,
                1700000000 + i,
                iso,
                "exif",
                "Malaysia",
                state,
                1 if i % 50 == 0 else 0,
                now,
                now,
            )
        )

    with db.transaction() as conn:
        conn.executemany(
            """
            INSERT INTO media_items (
                id, source_id, relative_path, file_name, extension, media_type,
                size_bytes, mtime_ns, captured_at_utc, date_source,
                geo_country, geo_state, is_favorite, availability, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?, ?);
            """,
            rows_media,
        )
        conn.execute("ANALYZE;")

    # Benchmark unified chronological gallery query (first page of 50,000 items)
    t0 = time.perf_counter()
    page, total = repo.list_media(limit=120, offset=0)
    page_ms = (time.perf_counter() - t0) * 1000.0
    assert total == total_rows
    assert len(page) == 120
    assert page_ms < 100.0, f"50k gallery page query too slow: {page_ms:.1f} ms"

    # Benchmark timeline buckets across 50,000 items
    t1 = time.perf_counter()
    buckets = repo.list_media_buckets()
    bucket_ms = (time.perf_counter() - t1) * 1000.0
    assert len(buckets) == 72  # 6 years * 12 months
    assert bucket_ms < 600.0, f"50k timeline buckets too slow: {bucket_ms:.1f} ms"

    # Benchmark online compressed backup & restore integrity on a 50k-row SQLite DB
    backups_dir = tmp_path / "Backups"
    snap = create_online_backup(db, backups_dir, reason="scale50k")
    assert snap.media_count == total_rows
    assert snap.size_bytes > 0
    restored = restore_backup(db, backups_dir, snap.filename)
    assert restored["media_count"] == total_rows


def test_mid_sync_crash_recovery_and_drive_disconnect_reconnect_chaos(tmp_path: Path) -> None:
    """Mid-sync interruption resumes cleanly with zero duplicates; offline drive preserves IDs."""
    db = DatabaseManager(tmp_path / "Database" / "chaos.db")
    thumbs = tmp_path / "Thumbnails"
    thumbs.mkdir(parents=True)
    with db.connection() as conn:
        run_migrations(conn)

    ext_drive = tmp_path / "Drive3"
    ext_drive.mkdir(parents=True)
    for i in range(12):
        Image.new("RGB", (240, 180), color=(30 + i * 15, 90, 150)).save(
            ext_drive / f"IMG_202504{i + 1:02d}_100000.jpg",
            format="JPEG",
        )

    repo = CatalogRepository(db)
    src = repo.create_source(name="Drive3", source_type="external", root_path=str(ext_drive))

    # 1. Simulate forced mid-scan cancellation after processing 4 items
    cancel_ev = threading.Event()

    def _interrupt_after_4(stats) -> None:  # type: ignore[no-untyped-def]
        if stats.files_processed >= 4:
            cancel_ev.set()

    SyncEngine(
        db=db,
        thumbnails_dir=thumbs,
        cancel_event=cancel_ev,
        on_progress=_interrupt_after_4,
    ).sync_sources(source_id=src.id)

    partial_items, partial_total = repo.list_media(limit=50)
    assert 4 <= partial_total < 12

    # Verify zero DB corruption after forced interruption
    with db.connection() as conn:
        assert conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"

    # 2. Resume sync -> remaining files finish cleanly with zero duplicates
    SyncEngine(db=db, thumbnails_dir=thumbs).sync_sources(source_id=src.id)
    full_items, full_total = repo.list_media(limit=50)
    assert full_total == 12
    original_ids = {item.file_name: item.id for item in full_items}

    # 3. External drive disconnect chaos: temporarily rename Drive3 folder out of reach
    disconnected_path = tmp_path / "Drive3_UNPLUGGED"
    ext_drive.rename(disconnected_path)
    SyncEngine(db=db, thumbnails_dir=thumbs).sync_sources(source_id=src.id)

    src_after_unplug = next(s for s in repo.list_sources() if s.id == src.id)
    assert src_after_unplug.status == "offline"
    offline_items, offline_total = repo.list_media(limit=50)
    assert offline_total == 12
    assert all(item.availability == "offline" for item in offline_items)

    # 4. Reconnect drive -> sync restores online status and preserves every media_id 100%!
    disconnected_path.rename(ext_drive)
    SyncEngine(db=db, thumbnails_dir=thumbs).sync_sources(source_id=src.id)

    src_reconnected = next(s for s in repo.list_sources() if s.id == src.id)
    assert src_reconnected.status == "online"
    reconnected_items, reconnected_total = repo.list_media(limit=50)
    assert reconnected_total == 12
    assert all(item.availability == "available" for item in reconnected_items)
    assert {item.file_name: item.id for item in reconnected_items} == original_ids
