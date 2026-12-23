"""Comprehensive Milestone 1 tests: date waterfall, fast sync, moves, offline cache, & gallery."""

from __future__ import annotations

import json
import struct
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from photolibrary_engine.db import CatalogRepository, DatabaseManager, run_migrations
from photolibrary_engine.media.date_waterfall import (
    extract_mp4_mvhd_creation_and_duration,
    resolve_capture_date,
)
from photolibrary_engine.scanner.hashing import compute_sha256
from photolibrary_engine.scanner.sync import SyncEngine


def _make_jpeg(
    path: Path,
    *,
    size: tuple[int, int] = (640, 480),
    color: tuple[int, int, int] = (40, 120, 210),
    exif_dt: str | None = None,
    exif_offset: str | None = None,
    camera_make: str | None = None,
    camera_model: str | None = None,
    gps_lat_dms: tuple[float, float, float] | None = None,
    gps_lon_dms: tuple[float, float, float] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    if camera_make:
        exif[271] = camera_make
    if camera_model:
        exif[272] = camera_model
    if exif_dt or exif_offset:
        exif_ifd: dict[int, object] = {}
        if exif_dt:
            exif_ifd[36867] = exif_dt
        if exif_offset:
            exif_ifd[36881] = exif_offset
        exif[34665] = exif_ifd
    if gps_lat_dms and gps_lon_dms:
        exif[34853] = {
            1: "N",
            2: gps_lat_dms,
            3: "E",
            4: gps_lon_dms,
        }
    img.save(path, format="JPEG", exif=exif.tobytes() if len(exif) else b"")


def _make_minimal_mp4_with_mvhd(path: Path, *, created_dt: datetime, duration_sec: int) -> None:
    """Write a minimal valid ISO BMFF ftyp + moov/mvhd file to test pure-Python video parsing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mac_epoch_delta = 2082844800
    creation_mac = int(created_dt.timestamp()) + mac_epoch_delta
    timescale = 1000
    duration = duration_sec * timescale

    ftyp_payload = b"isom\x00\x00\x02\x00isommp41"
    ftyp = struct.pack(">I4s", 8 + len(ftyp_payload), b"ftyp") + ftyp_payload

    # Version 0 mvhd box (108 bytes total)
    mvhd_body = struct.pack(
        ">B3sIIII", 0, b"\x00\x00\x00", creation_mac, creation_mac, timescale, duration
    )
    mvhd_body += b"\x00" * (100 - len(mvhd_body))
    mvhd = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + mvhd_body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd

    path.write_bytes(ftyp + moov)


def test_capture_date_waterfall_all_five_levels(tmp_path: Path) -> None:
    dummy = tmp_path / "plain.jpg"
    dummy.write_bytes(b"abc")
    mtime_ns = int(datetime(2020, 1, 2, 3, 4, 5, tzinfo=UTC).timestamp() * 1e9)

    # 1. EXIF + timezone offset (+08:00 -> UTC)
    d1 = resolve_capture_date(
        file_path=dummy,
        mtime_ns=mtime_ns,
        exif_datetime="2025:12:14 18:30:00",
        exif_offset="+08:00",
    )
    assert d1.date_source == "exif"
    assert d1.captured_at_utc.startswith("2025-12-14T10:30:00+00:00")
    assert d1.tz_offset == "+08:00"

    # 2. Video container mvhd (pure-Python parser without ffprobe)
    mp4 = tmp_path / "clip.mp4"
    _make_minimal_mp4_with_mvhd(
        mp4,
        created_dt=datetime(2025, 6, 10, 9, 15, 0, tzinfo=UTC),
        duration_sec=12,
    )
    vid_date, dur_ms = extract_mp4_mvhd_creation_and_duration(mp4)
    assert vid_date is not None and vid_date.date_source == "video"
    assert vid_date.captured_at_utc.startswith("2025-06-10T09:15:00")
    assert dur_ms == 12000

    # 3. Google Takeout sidecar JSON
    takeout_photo = tmp_path / "old_scan.jpg"
    takeout_photo.write_bytes(b"xyz")
    sidecar = tmp_path / "old_scan.jpg.json"
    taken_ts = int(datetime(2023, 8, 31, 12, 0, tzinfo=UTC).timestamp())
    sidecar.write_text(
        json.dumps({"photoTakenTime": {"timestamp": str(taken_ts)}}),
        encoding="utf-8",
    )
    d3 = resolve_capture_date(file_path=takeout_photo, mtime_ns=mtime_ns)
    assert d3.date_source == "sidecar"
    assert d3.captured_at_utc.startswith("2023-08-31T12:00:00")

    # 4. Filename patterns (camera + WhatsApp)
    cam_file = tmp_path / "IMG_20241105_204510.jpg"
    cam_file.write_bytes(b"1")
    d4a = resolve_capture_date(file_path=cam_file, mtime_ns=mtime_ns)
    assert d4a.date_source == "filename"
    assert d4a.captured_at_utc.startswith("2024-11-05T20:45:10")

    wa_file = tmp_path / "VID-20250501-WA0012.mp4"
    wa_file.write_bytes(b"1")
    d4b = resolve_capture_date(file_path=wa_file, mtime_ns=mtime_ns)
    assert d4b.date_source == "filename"
    assert d4b.captured_at_utc.startswith("2025-05-01T12:00:00")

    # 5. mtime fallback
    d5 = resolve_capture_date(file_path=dummy, mtime_ns=mtime_ns)
    assert d5.date_source == "mtime"
    assert d5.captured_at_utc.startswith("2020-01-02T03:04:05")


def test_sync_engine_fast_resync_move_reconcile_live_photos_and_offline(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "AppData" / "Database" / "photolibrary.db")
    thumbs_dir = tmp_path / "AppData" / "Cache" / "Thumbnails"
    thumbs_dir.mkdir(parents=True)
    with db.connection() as conn:
        run_migrations(conn)

    dev1 = tmp_path / "Originals" / "Device1"
    dev2 = tmp_path / "Originals" / "Device2"
    p1 = dev1 / "trip" / "beach_sunset.jpg"
    p2 = dev1 / "IMG_9000.jpg"
    p2_mov = dev1 / "IMG_9000.mov"
    p3 = dev2 / "IMG_20240704_150000.jpg"

    _make_jpeg(
        p1,
        color=(255, 130, 50),
        exif_dt="2025:12:14 18:30:00",
        exif_offset="+08:00",
        camera_make="Sony",
        camera_model="ILCE-7M4",
        gps_lat_dms=(5.0, 18.0, 42.0),
        gps_lon_dms=(103.0, 7.0, 56.0),
    )
    _make_jpeg(p2, color=(60, 180, 90), exif_dt="2025:11:01 10:00:00")
    _make_minimal_mp4_with_mvhd(
        p2_mov,
        created_dt=datetime(2025, 11, 1, 10, 0, 0, tzinfo=UTC),
        duration_sec=3,
    )
    _make_jpeg(p3, color=(20, 80, 200))

    # Record original byte digests to prove strict non-destructive behavior
    original_hashes = {
        p1: compute_sha256(p1),
        p2: compute_sha256(p2),
        p2_mov: compute_sha256(p2_mov),
        p3: compute_sha256(p3),
    }

    repo = CatalogRepository(db)
    s1 = repo.create_source(name="Device1", source_type="managed", root_path=str(dev1))
    s2 = repo.create_source(name="Device2", source_type="external", root_path=str(dev2))

    engine = SyncEngine(db=db, thumbnails_dir=thumbs_dir)
    first = engine.sync_sources()
    assert first.added == 4
    assert first.unchanged == 0
    assert first.thumbnails_generated == 3  # 3 JPEGs (mov skipped without ffmpeg)
    assert first.errors_count == 0

    # Verify original files untouched byte-for-byte
    for path, expected_hash in original_hashes.items():
        assert compute_sha256(path) == expected_hash

    # Verify unified chronological ordering & EXIF + Live Photo pairing
    # (3s companion IMG_9000.mov is paired and hidden from the main gallery grid)
    items, total = repo.list_media(limit=20, offset=0)
    assert total == 3
    assert items[0].file_name == "beach_sunset.jpg"
    assert items[0].source_name == "Device1"
    assert items[0].has_thumb_sm is True
    assert items[0].has_thumb_md is True

    detail = repo.get_media_detail(items[0].id)
    assert detail is not None
    assert detail.camera_make == "Sony"
    assert detail.camera_model == "ILCE-7M4"
    assert detail.gps_lat is not None and 5.30 < detail.gps_lat < 5.33
    assert detail.gps_lon is not None and 103.12 < detail.gps_lon < 103.14

    live_still = next(i for i in items if i.file_name == "IMG_9000.jpg")
    assert live_still.live_photo_group_id is not None
    assert live_still.motion_type == "apple_live"
    assert live_still.has_motion_video is True
    with db.connection() as conn:
        paired_rows = conn.execute(
            """
            SELECT file_name, live_photo_group_id, is_live_companion
            FROM media_items
            WHERE file_name LIKE 'IMG_9000%'
            ORDER BY file_name ASC;
            """
        ).fetchall()
    assert len(paired_rows) == 2
    assert paired_rows[0]["live_photo_group_id"] == paired_rows[1]["live_photo_group_id"]
    assert {str(r["file_name"]): int(r["is_live_companion"]) for r in paired_rows} == {
        "IMG_9000.jpg": 0,
        "IMG_9000.mov": 1,
    }

    # Second sync with no changes must fast-skip everything
    second = engine.sync_sources()
    assert second.added == 0
    assert second.moved == 0
    assert second.unchanged == 4

    # Move & rename beach_sunset.jpg inside Device1 -> media_id MUST be preserved
    original_id = items[0].id
    moved_path = dev1 / "favorites" / "terengganu_sunset.jpg"
    moved_path.parent.mkdir(parents=True, exist_ok=True)
    p1.rename(moved_path)

    third = engine.sync_sources()
    assert third.moved == 1
    assert third.added == 0
    assert third.missing == 0

    reconciled = repo.get_media_detail(original_id)
    assert reconciled is not None
    assert reconciled.item.file_name == "terengganu_sunset.jpg"
    assert reconciled.item.relative_path == "favorites/terengganu_sunset.jpg"
    assert reconciled.item.availability == "available"

    # Simulate disconnecting Device2 -> status offline, media preserved with cached thumbs!
    dev2_parked = tmp_path / "Originals" / "Device2_UNPLUGGED"
    dev2.rename(dev2_parked)

    fourth = engine.sync_sources()
    assert fourth.sources_offline == 1
    dev2_items, dev2_total = repo.list_media(source_id=s2.id)
    assert dev2_total == 1
    assert dev2_items[0].availability == "offline"
    assert dev2_items[0].has_thumb_sm is True

    # Reconnect Device2 -> restores availability automatically without re-adding
    dev2_parked.rename(dev2)
    fifth = engine.sync_sources()
    assert fifth.sources_offline == 0
    assert fifth.added == 0
    dev2_restored, _ = repo.list_media(source_id=s2.id)
    assert dev2_restored[0].availability == "available"
    assert s1.id != s2.id


def test_api_sync_gallery_buckets_thumbnails_and_offline_original(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    dev1 = tmp_path / "Originals" / "Device1"
    photo = dev1 / "terengganu_beach.jpg"
    _make_jpeg(photo, exif_dt="2025:12:20 17:45:00", exif_offset="+08:00")

    reg = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(dev1)},
    )
    assert reg.status_code == 201
    source_id = reg.json()["id"]

    # Trigger background sync via API
    sync_start = client.post("/api/v1/sync", headers=auth_headers, json={"source_id": source_id})
    assert sync_start.status_code == 200

    # Wait briefly for background sync thread to complete
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        st = client.get("/api/v1/sync/status", headers=auth_headers).json()
        if st["state"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert st["state"] == "completed"
    assert st["stats"]["added"] == 1

    # Query gallery + search + buckets
    gallery = client.get("/api/v1/media", headers=auth_headers).json()
    assert gallery["total"] == 1
    media_id = gallery["items"][0]["id"]

    fts_hit = client.get("/api/v1/media?search=terengganu", headers=auth_headers).json()
    assert fts_hit["total"] == 1

    buckets = client.get("/api/v1/media/buckets", headers=auth_headers).json()
    assert buckets == [{"year_month": "2025-12", "count": 1}]

    # Sharded WebP thumbnail & full original stream
    thumb_resp = client.get(f"/api/v1/media/{media_id}/thumb/sm", headers=auth_headers)
    assert thumb_resp.status_code == 200
    assert thumb_resp.headers["content-type"] == "image/webp"
    assert "immutable" in thumb_resp.headers["cache-control"]

    orig_resp = client.get(f"/api/v1/media/{media_id}/original", headers=auth_headers)
    assert orig_resp.status_code == 200
    assert len(orig_resp.content) == photo.stat().st_size

    # Disconnecting source keeps thumbnail 200 OK while original returns 503 cleanly
    parked = tmp_path / "Originals" / "Device1_OFFLINE"
    dev1.rename(parked)
    assert client.get(f"/api/v1/media/{media_id}/thumb/sm", headers=auth_headers).status_code == 200
    assert client.get(f"/api/v1/media/{media_id}/original", headers=auth_headers).status_code == 503
    parked.rename(dev1)


def test_real_video_ffprobe_metadata_and_webp_poster_thumbnail(tmp_path: Path) -> None:
    import subprocess

    import pytest

    from photolibrary_engine.media import extract_metadata, generate_thumbnails
    from photolibrary_engine.media.tools import find_tool

    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")

    video_path = tmp_path / "sample_20251222_120000.mp4"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=dodgerblue:s=320x240:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video_path),
        ],
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors="ignore")

    meta = extract_metadata(video_path, "video", video_path.stat().st_mtime_ns)
    assert meta.width == 320
    assert meta.height == 240
    assert meta.duration_ms is not None and meta.duration_ms >= 1000
    assert meta.video_codec == "h264"

    thumbs_dir = tmp_path / "Cache" / "Thumbnails"
    res = generate_thumbnails(
        media_id="abcd1234-test-video",
        file_path=video_path,
        media_type="video",
        thumbnails_dir=thumbs_dir,
    )
    assert res.status == "done"
    assert res.sm_relpath is not None and (thumbs_dir / res.sm_relpath).is_file()
    assert res.md_relpath is not None and (thumbs_dir / res.md_relpath).is_file()
    assert res.placeholder_data_uri is not None and res.placeholder_data_uri.startswith(
        "data:image/webp;base64,"
    )
