"""Milestone 2 tests: offline geocoding, virtual/smart albums, metadata fixes, dupes, & import."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from photolibrary_engine.scanner.hashing import compute_sha256


def _make_textured_jpeg(
    path: Path,
    *,
    size: tuple[int, int] = (640, 480),
    seed_offset: int = 0,
    exif_dt: str | None = None,
    camera_make: str | None = None,
    camera_model: str | None = None,
    gps_lat_dms: tuple[float, float, float] | None = None,
    gps_lon_dms: tuple[float, float, float] | None = None,
    quality: int = 92,
) -> None:
    """Create a rich textured JPEG so perceptual dHash distinguishes distinct vs similar scenes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (25, 45, 70))
    draw = ImageDraw.Draw(img)
    w, h = size
    # Sky gradient bands + sun + geometric coastline so dHash has strong structure
    draw.rectangle([0, 0, w, int(h * 0.55)], fill=(240, 140 + seed_offset, 70))
    draw.ellipse(
        [int(w * 0.65), int(h * 0.12), int(w * 0.85), int(h * 0.35)],
        fill=(255, 240, 180),
    )
    draw.polygon(
        [(0, int(h * 0.6)), (int(w * 0.45), int(h * 0.48)), (w, int(h * 0.65)), (w, h), (0, h)],
        fill=(30 + seed_offset, 90, 140),
    )

    exif = Image.Exif()
    if camera_make:
        exif[271] = camera_make
    if camera_model:
        exif[272] = camera_model
    if exif_dt:
        exif[34665] = {36867: exif_dt}
    if gps_lat_dms and gps_lon_dms:
        exif[34853] = {1: "N", 2: gps_lat_dms, 3: "E", 4: gps_lon_dms}

    img.save(path, format="JPEG", quality=quality, exif=exif.tobytes() if len(exif) else b"")


def _wait_for_sync(client: TestClient, auth_headers: dict[str, str]) -> dict[str, object]:
    deadline = time.monotonic() + 15.0
    st: dict[str, object] = {}
    while time.monotonic() < deadline:
        st = client.get("/api/v1/sync/status", headers=auth_headers).json()
        if st["state"] in ("completed", "failed"):
            return st
        time.sleep(0.05)
    return st


def test_offline_geocoding_virtual_and_smart_albums_and_metadata_overrides(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    dev1 = tmp_path / "Originals" / "Device1"
    photo_path = dev1 / "beach_2025.jpg"
    # Kuala Terengganu coordinates (5.3117° N, 103.1324° E)
    _make_textured_jpeg(
        photo_path,
        exif_dt="2025:12:14 18:15:00",
        camera_make="Sony",
        camera_model="A7IV",
        gps_lat_dms=(5.0, 18.0, 42.0),
        gps_lon_dms=(103.0, 7.0, 56.0),
    )
    orig_sha = compute_sha256(photo_path)
    orig_mtime = photo_path.stat().st_mtime_ns

    src = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(dev1)},
    ).json()

    client.post("/api/v1/sync", headers=auth_headers, json={"source_id": src["id"]})
    st = _wait_for_sync(client, auth_headers)
    assert st["state"] == "completed"

    # 1. Offline reverse geocoding resolves Terengganu, Malaysia + FTS search works
    gallery = client.get("/api/v1/media?search=Terengganu", headers=auth_headers).json()
    assert gallery["total"] == 1
    item = gallery["items"][0]
    media_id = item["id"]
    assert item["geo_country"] == "Malaysia"
    assert item["geo_state"] == "Terengganu"
    assert item["geo_city"] == "Kuala Terengganu"

    facets = client.get("/api/v1/media/facets", headers=auth_headers).json()
    assert any(s["value"] == "Terengganu" for s in facets["states"])
    assert any("Sony A7IV" in c["value"] for c in facets["cameras"])

    # 2. One photo belongs to multiple manual virtual albums without duplicating original
    alb_beach = client.post(
        "/api/v1/albums",
        headers=auth_headers,
        json={"title": "Beach", "album_type": "manual"},
    ).json()
    alb_sunset = client.post(
        "/api/v1/albums",
        headers=auth_headers,
        json={"title": "Sunset", "album_type": "manual"},
    ).json()

    assert (
        client.post(
            f"/api/v1/albums/{alb_beach['id']}/items",
            headers=auth_headers,
            json={"media_ids": [media_id]},
        ).json()["affected_count"]
        == 1
    )
    assert (
        client.post(
            f"/api/v1/albums/{alb_sunset['id']}/items",
            headers=auth_headers,
            json={"media_ids": [media_id]},
        ).json()["affected_count"]
        == 1
    )

    assert (
        client.get(f"/api/v1/media?album_id={alb_beach['id']}", headers=auth_headers).json()[
            "total"
        ]
        == 1
    )
    assert (
        client.get(f"/api/v1/media?album_id={alb_sunset['id']}", headers=auth_headers).json()[
            "total"
        ]
        == 1
    )

    # Removing from Beach keeps Sunset intact; deleting Sunset never touches original file
    client.request(
        "DELETE",
        f"/api/v1/albums/{alb_beach['id']}/items",
        headers=auth_headers,
        json={"media_ids": [media_id]},
    )
    assert (
        client.get(f"/api/v1/media?album_id={alb_beach['id']}", headers=auth_headers).json()[
            "total"
        ]
        == 0
    )
    assert (
        client.delete(f"/api/v1/albums/{alb_sunset['id']}", headers=auth_headers).status_code == 204
    )
    assert photo_path.is_file()

    # 3. Smart Rule Album dynamically tracks favorites in Terengganu
    smart = client.post(
        "/api/v1/albums",
        headers=auth_headers,
        json={
            "title": "Terengganu Favorites",
            "album_type": "smart",
            "smart_filter": {"favorites_only": True, "geo_state": "Terengganu"},
        },
    ).json()
    assert smart["item_count"] == 0

    # 4. Non-destructive metadata overrides (favorite + caption + date override)
    patched = client.patch(
        f"/api/v1/media/{media_id}",
        headers=auth_headers,
        json={
            "is_favorite": True,
            "user_caption": "Golden hour nasi dagang trip",
            "captured_at_utc": "2025-12-15T09:00:00+00:00",
        },
    ).json()
    assert patched["is_favorite"] is True
    assert patched["date_source"] == "user_override"
    assert patched["user_caption"] == "Golden hour nasi dagang trip"

    # Original file on disk must be 100% unchanged!
    assert compute_sha256(photo_path) == orig_sha
    assert photo_path.stat().st_mtime_ns == orig_mtime

    # Caption is immediately searchable via FTS5, and Smart Album now shows 1 item
    cap_hit = client.get("/api/v1/media?search=dagang", headers=auth_headers).json()
    assert cap_hit["total"] == 1
    smart_media = client.get(f"/api/v1/media?album_id={smart['id']}", headers=auth_headers).json()
    assert smart_media["total"] == 1


def test_duplicates_exact_near_dismiss_safe_quarantine_and_copy_in_importer(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    dev1 = tmp_path / "Originals" / "Device1"
    dev2 = tmp_path / "Originals" / "Device2"
    sd_card = tmp_path / "SDCard_DCIM"

    # High-res original in Device1 + exact byte copy in Device2 + slightly lower-res near copy
    high_res = dev1 / "sunset_hd.jpg"
    exact_copy = dev2 / "sunset_hd_backup.jpg"
    near_copy = dev1 / "sunset_compressed.jpg"

    _make_textured_jpeg(high_res, size=(800, 600), quality=95, exif_dt="2025:10:01 18:00:00")
    exact_copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(high_res, exact_copy)
    # Near-duplicate: same scene resized slightly & re-saved with lower JPEG quality
    with Image.open(high_res) as im:
        im.resize((400, 300), Image.Resampling.LANCZOS).save(near_copy, format="JPEG", quality=60)

    s1 = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(dev1)},
    ).json()
    client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device2", "source_type": "managed", "root_path": str(dev2)},
    )
    client.post("/api/v1/sync", headers=auth_headers)
    assert _wait_for_sync(client, auth_headers)["state"] == "completed"

    # 1. Duplicate scan finds 1 exact group AND 1 near-duplicate group
    scan = client.post("/api/v1/duplicates/scan", headers=auth_headers).json()
    assert scan["exact_groups"] == 1
    assert scan["near_groups"] == 1

    groups = client.get("/api/v1/duplicates", headers=auth_headers).json()
    exact_grp = next(g for g in groups if g["match_type"] == "exact")
    near_grp = next(g for g in groups if g["match_type"] == "near")

    # Highest-resolution copy is recommended keep in near-duplicate group
    rec = next(m for m in near_grp["items"] if m["is_recommended_keep"])
    assert rec["media"]["width"] == 800

    # Dismiss near-duplicate group -> re-scan preserves dismissal
    assert (
        client.post(
            f"/api/v1/duplicates/{near_grp['id']}/dismiss", headers=auth_headers
        ).status_code
        == 204
    )
    rescan = client.post("/api/v1/duplicates/scan", headers=auth_headers).json()
    assert rescan["near_groups"] == 0
    assert rescan["dismissed_preserved"] == 1

    # 2. Safe delete using quarantine mode (never permanent unlink; requires confirm=true)
    client.patch(
        "/api/v1/settings",
        headers=auth_headers,
        json={"safe_delete_mode": "quarantine"},
    )
    copy_to_remove = next(
        m["media"]["id"] for m in exact_grp["items"] if not m["is_recommended_keep"]
    )
    assert (
        client.post(
            f"/api/v1/media/{copy_to_remove}/delete-original",
            headers=auth_headers,
            json={"confirm": False},
        ).status_code
        == 400
    )

    trashed = client.post(
        f"/api/v1/media/{copy_to_remove}/delete-original",
        headers=auth_headers,
        json={"confirm": True},
    )
    assert trashed.status_code == 200
    trashed_body = trashed.json()
    assert trashed_body["mode"] == "quarantine"
    assert Path(trashed_body["quarantine_path"]).is_file()
    assert not Path(trashed_body["original_path"]).exists()

    # Exact duplicate group is now resolved
    assert client.get("/api/v1/duplicates", headers=auth_headers).json() == []

    # 3. Copy-In Import Wizard: skips existing SHA-256 duplicate, copies only brand-new file
    sd_dup = sd_card / "already_have.jpg"
    sd_new = sd_card / "brand_new_shot.jpg"
    sd_card.mkdir(parents=True, exist_ok=True)
    shutil.copy2(high_res if high_res.exists() else exact_copy, sd_dup)
    _make_textured_jpeg(
        sd_new, size=(640, 480), seed_offset=60, exif_dt="2025:12:22 10:00:00"
    )
    sd_new_sha = compute_sha256(sd_new)

    preview = client.post(
        "/api/v1/import/preview",
        headers=auth_headers,
        json={"import_dir": str(sd_card)},
    ).json()
    assert preview["total_found"] == 2
    assert preview["new_count"] == 1
    assert preview["duplicate_skipped_count"] == 1

    exec_resp = client.post(
        "/api/v1/import/execute",
        headers=auth_headers,
        json={"import_dir": str(sd_card), "target_source_id": s1["id"], "auto_sync": True},
    ).json()
    assert exec_resp["copied_count"] == 1
    assert exec_resp["skipped_duplicates"] == 1
    assert exec_resp["failed_count"] == 0

    # Source SD card files remain 100% untouched, and copied file is SHA-256 verified!
    assert sd_dup.is_file() and sd_new.is_file()
    copied_dest = dev1 / "2025" / "2025-12" / "brand_new_shot.jpg"
    assert copied_dest.is_file()
    assert compute_sha256(copied_dest) == sd_new_sha
    assert _wait_for_sync(client, auth_headers)["state"] == "completed"
