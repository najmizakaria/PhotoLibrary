"""Milestone 5 tests: Memories generators, non-destructive editing, video sprites & scene search."""

from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photolibrary_engine.ai.hybrid_search import HybridSearchEngine
from photolibrary_engine.media.tools import find_tool
from photolibrary_engine.media.video_intel import extract_video_keyframes
from photolibrary_engine.scanner.sync import SyncEngine


class _ColorSceneEmbedder:
    """Deterministic 768-dim embedder mapping dominant RGB color to orthogonal vector axes."""

    model_version = "test-video-color-v1"

    def is_downloaded(self) -> bool:
        return True

    def embed_image(self, image_path: Path) -> np.ndarray:
        with Image.open(image_path) as img:
            arr = np.asarray(img.convert("RGB"), dtype=np.float32)
        mean_rgb = arr.mean(axis=(0, 1))
        vec = np.zeros(768, dtype=np.float32)
        vec[0] = float(mean_rgb[0])  # Red channel
        vec[1] = float(mean_rgb[1])  # Green channel
        vec[2] = float(mean_rgb[2])  # Blue channel
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    def embed_text(self, query: str) -> np.ndarray:
        vec = np.zeros(768, dtype=np.float32)
        low = query.lower()
        if "red" in low or "fire" in low:
            vec[0] = 1.0
        if "green" in low or "forest" in low:
            vec[1] = 1.0
        if "blue" in low or "ocean" in low:
            vec[2] = 1.0
        if np.linalg.norm(vec) == 0:
            vec[5] = 1.0
        return vec / np.linalg.norm(vec)


def _create_three_scene_mp4(dest: Path) -> bool:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return False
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
            "color=c=red:s=320x240:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x240:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=320x240:d=2",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[outv]",
            "-map",
            "[outv]",
            "-pix_fmt",
            "yuv420p",
            str(dest),
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    return proc.returncode == 0 and dest.is_file()


def test_video_sprite_generation_and_timestamped_scene_search(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    originals = tmp_path / "Originals" / "Device1"
    originals.mkdir(parents=True)
    video_file = originals / "VID_20251201_140000.mp4"
    if not _create_three_scene_mp4(video_file):
        pytest.skip("FFmpeg unavailable to synthesize test video.")

    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources(source_id=src_resp.json()["id"])

    media_list = client.get("/api/v1/media", headers=auth_headers).json()["items"]
    assert len(media_list) == 1
    video_item = media_list[0]
    vid_id = video_item["id"]
    assert video_item["media_type"] == "video"

    # 1. On-the-fly video storyboard sprite endpoint returns WebP + X-Sprite-Frames
    sprite_resp = client.get(f"/api/v1/media/{vid_id}/sprite", headers=auth_headers)
    assert sprite_resp.status_code == 200
    assert sprite_resp.headers["content-type"] == "image/webp"
    assert int(sprite_resp.headers["x-sprite-frames"]) >= 4

    # Subsequent media listing reports cached sprite metadata
    refreshed = client.get("/api/v1/media", headers=auth_headers).json()["items"][0]
    assert refreshed["has_video_sprite"] is True
    assert refreshed["video_sprite_frames"] >= 4

    # 2. Extract real FFmpeg scene-change keyframes & embed into VideoKeyframeVectorStore
    kfs = extract_video_keyframes(
        media_id=vid_id,
        video_path=video_file,
        duration_ms=video_item["duration_ms"] or 6000,
        video_previews_dir=client.app.state.config.video_previews_dir,
    )
    assert len(kfs) >= 3

    embedder = _ColorSceneEmbedder()
    payload = [(kf.timestamp_ms, kf.relpath, embedder.embed_image(kf.abs_path)) for kf in kfs]
    client.app.state.video_vector_store.upsert_video_keyframes(
        vid_id,
        payload,
        model_ver=embedder.model_version,
    )
    client.app.state.hybrid_search = HybridSearchEngine(
        db=client.app.state.db,
        vector_store=client.app.state.vector_store,
        video_vector_store=client.app.state.video_vector_store,
        embedder=embedder,
    )

    # Search for the BLUE scene (2s..4s) -> must return timestamp near 2000ms!
    res_blue = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "blue ocean", "limit": 10},
    )
    assert res_blue.status_code == 200
    blue_hits = res_blue.json()["hits"]
    assert len(blue_hits) == 1
    assert blue_hits[0]["media"]["id"] == vid_id
    assert 1500 <= blue_hits[0]["matched_timestamp_ms"] <= 3900
    assert any("Scene @" in r for r in blue_hits[0]["match_reasons"])

    # Search for the GREEN scene (4s..6s) -> must return timestamp near 4000ms!
    res_green = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "green forest", "limit": 10},
    )
    assert res_green.status_code == 200
    green_hits = res_green.json()["hits"]
    assert len(green_hits) == 1
    assert 3800 <= green_hits[0]["matched_timestamp_ms"] <= 6000


def test_all_five_memory_generators_and_non_destructive_editing(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    originals = tmp_path / "Originals" / "Device1"
    originals.mkdir(parents=True)

    today = datetime.now(UTC).date()
    otd_mmdd = f"{today.month:02d}{today.day:02d}"
    prev_y1 = today.year - 1
    prev_y2 = today.year - 2

    # Seed photos across all 5 memory categories
    specs: list[tuple[str, tuple[int, int, int]]] = [
        # On This Day (prior years matching today's MM-DD)
        (f"IMG_{prev_y1}{otd_mmdd}_090000.jpg", (210, 120, 80)),
        (f"IMG_{prev_y2}{otd_mmdd}_110000.jpg", (90, 160, 210)),
        # Geo-Clustered Trip (4 days in Terengganu)
        ("IMG_20251110_100000.jpg", (40, 150, 190)),
        ("IMG_20251110_140000.jpg", (50, 160, 200)),
        ("IMG_20251111_110000.jpg", (60, 170, 210)),
        ("IMG_20251112_160000.jpg", (70, 180, 220)),
        # Burst Event (9 photos on one active day in Aug 2025)
        *[
            (f"IMG_20250815_10{i:02d}00.jpg", (120 + i * 10, 80, 160))
            for i in range(9)
        ],
    ]
    for fname, rgb in specs:
        Image.new("RGB", (640, 480), color=rgb).save(originals / fname, format="JPEG", quality=92)

    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources(source_id=src_resp.json()["id"])

    all_items = client.get("/api/v1/media?limit=100", headers=auth_headers).json()["items"]
    by_name = {i["file_name"]: i["id"] for i in all_items}

    # Tag the 4 Terengganu trip photos with offline location metadata
    trip_ids = [
        by_name["IMG_20251110_100000.jpg"],
        by_name["IMG_20251110_140000.jpg"],
        by_name["IMG_20251111_110000.jpg"],
        by_name["IMG_20251112_160000.jpg"],
    ]
    for mid in trip_ids:
        client.app.state.repository.update_media_metadata(
            mid,
            {"geo_country": "Malaysia", "geo_state": "Terengganu", "geo_city": "Kuala Terengganu"},
        )

    # Mark one trip photo favorite so it wins cover scoring
    fav_trip_id = trip_ids[2]
    client.app.state.repository.update_media_metadata(fav_trip_id, {"is_favorite": True})

    # Seed a named person ("Najmi") across 4 photos for People Spotlight
    now = datetime.now(UTC).isoformat()
    person_id = str(uuid.uuid4())
    with client.app.state.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO people (id, display_name, is_self, is_hidden, created_at, updated_at)
            VALUES (?, 'Najmi', 1, 0, ?, ?);
            """,
            (person_id, now, now),
        )
        for mid in trip_ids:
            conn.execute(
                """
                INSERT INTO face_detections (
                    id, media_id, bbox_x, bbox_y, bbox_w, bbox_h,
                    det_confidence, quality_score, person_id,
                    assignment_source, created_at, updated_at
                )
                VALUES (?, ?, 0.2, 0.2, 0.3, 0.3, 0.95, 180.0, ?, 'user_confirmed', ?, ?);
                """,
                (str(uuid.uuid4()), mid, person_id, now, now),
            )

    # 1. Generate all 5 memory types
    gen = client.post("/api/v1/memories/generate", headers=auth_headers)
    assert gen.status_code == 200
    assert gen.json()["created"] >= 5

    memories = client.get("/api/v1/memories", headers=auth_headers).json()
    found_types = {m["memory_type"] for m in memories}
    assert found_types == {"on_this_day", "yearly", "trip", "event", "person"}

    trip_mem = next(m for m in memories if m["memory_type"] == "trip")
    event_mem = next(m for m in memories if m["memory_type"] == "event")
    # Favorite photo should have won smart cover selection
    assert trip_mem["cover_media_id"] == fav_trip_id

    # 2. Edit memory (rename + subtitle + dates)
    patched = client.patch(
        f"/api/v1/memories/{trip_mem['id']}",
        headers=auth_headers,
        json={
            "title": "Family Terengganu Getaway",
            "subtitle": "Beach weekend",
            "start_date": "2025-11-10",
            "end_date": "2025-11-12",
        },
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Family Terengganu Getaway"
    assert patched.json()["is_user_edited"] is True

    # 3. Remove cover item from memory -> non-destructive (original intact, cover rotates!)
    rem = client.delete(
        f"/api/v1/memories/{trip_mem['id']}/items/{fav_trip_id}",
        headers=auth_headers,
    )
    assert rem.status_code == 204
    assert (originals / "IMG_20251111_110000.jpg").is_file()

    detail = client.get(f"/api/v1/memories/{trip_mem['id']}", headers=auth_headers).json()
    assert len(detail["items"]) == 3
    assert detail["memory"]["cover_media_id"] != fav_trip_id
    assert fav_trip_id not in {i["id"] for i in detail["items"]}

    # 4. Dismiss the event memory
    dism = client.patch(
        f"/api/v1/memories/{event_mem['id']}",
        headers=auth_headers,
        json={"is_dismissed": True},
    )
    assert dism.status_code == 200
    assert event_mem["id"] not in {
        m["id"] for m in client.get("/api/v1/memories", headers=auth_headers).json()
    }

    # 5. Re-running generator MUST preserve edits, removed items, and dismissals!
    gen2 = client.post("/api/v1/memories/generate", headers=auth_headers)
    assert gen2.status_code == 200
    assert gen2.json()["skipped_dismissed"] >= 1

    memories_after = client.get("/api/v1/memories", headers=auth_headers).json()
    assert event_mem["id"] not in {m["id"] for m in memories_after}
    trip_after = next(m for m in memories_after if m["id"] == trip_mem["id"])
    assert trip_after["title"] == "Family Terengganu Getaway"

    detail_after = client.get(f"/api/v1/memories/{trip_mem['id']}", headers=auth_headers).json()
    assert len(detail_after["items"]) == 3
    assert fav_trip_id not in {i["id"] for i in detail_after["items"]}
