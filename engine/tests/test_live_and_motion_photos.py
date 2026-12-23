"""Tests for Apple Live Photos (.JPG/.HEIC + .MOV) and Android/Samsung Motion Photos."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photolibrary_engine.maintenance.repair import cleanup_orphan_cache
from photolibrary_engine.media.motion_photo import detect_embedded_motion_photo
from photolibrary_engine.media.tools import find_tool
from photolibrary_engine.scanner.sync import SyncEngine


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _probe_video_codecs(path: Path) -> tuple[str | None, str | None]:
    ffprobe = find_tool("ffprobe")
    assert ffprobe, "ffprobe must be installed to inspect transcoded Live/Motion clips"
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    streams = json.loads(proc.stdout).get("streams") or []
    v_codec = next(
        (str(s.get("codec_name", "")).lower() for s in streams if s.get("codec_type") == "video"),
        None,
    )
    a_codec = next(
        (str(s.get("codec_name", "")).lower() for s in streams if s.get("codec_type") == "audio"),
        None,
    )
    return v_codec, a_codec


def _create_synthetic_video(
    dest: Path,
    *,
    duration_sec: float = 2.0,
    hevc: bool = False,
    with_audio: bool = True,
) -> bool:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return False

    codec_attempts: list[list[str]] = (
        [["-c:v", "libx265", "-tag:v", "hvc1"], ["-c:v", "mpeg4"]]
        if hevc
        else [["-c:v", "libx264", "-preset", "ultrafast"]]
    )

    for v_args in codec_attempts:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=320x240:rate=15:duration={duration_sec}",
        ]
        if with_audio:
            cmd.extend(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency=440:duration={duration_sec}",
                ]
            )
        cmd.extend(v_args)
        cmd.extend(["-pix_fmt", "yuv420p"])
        if with_audio:
            cmd.extend(["-c:a", "aac", "-b:a", "96k"])
        cmd.append(str(dest))
        proc = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
        if proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 1024:
            return True
    return False


def _create_large_jpeg_bytes(seed: int = 7) -> bytes:
    """Create a valid, high-detail JPEG exceeding 130 KB (realistic phone camera still)."""
    rng = np.random.default_rng(seed)
    pixels = rng.integers(0, 256, size=(640, 640, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(pixels, mode="RGB").save(buf, format="JPEG", quality=92)
    raw = buf.getvalue()
    assert len(raw) > 130_000, f"Expected JPEG > 130 KB, got {len(raw)}"
    return raw


def _inject_xmp_into_jpeg(jpeg_bytes: bytes, xmp_xml: bytes) -> bytes:
    """Insert a standards-compliant APP1 XMP segment right after the JPEG SOI marker."""
    assert jpeg_bytes[:2] == b"\xff\xd8"
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp_xml
    seg_len = len(payload) + 2
    app1 = b"\xff\xe1" + struct.pack(">H", seg_len) + payload
    return jpeg_bytes[:2] + app1 + jpeg_bytes[2:]


def _write_samsung_motion_photo(
    dest_jpg: Path,
    mp4_bytes: bytes,
    *,
    include_xmp: bool = True,
    include_seft: bool = True,
    seed: int = 11,
) -> None:
    jpeg = _create_large_jpeg_bytes(seed=seed)
    if include_xmp:
        xmp = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description '
            b'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
            b'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
            b'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" '
            b'GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1">'
            b"<Container:Directory><rdf:Seq>"
            b'<rdf:li rdf:parseType="Resource">'
            b'<Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary"/>'
            b"</rdf:li>"
            b'<rdf:li rdf:parseType="Resource">'
            b'<Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" '
            b'Item:Length="'
            + str(len(mp4_bytes)).encode("ascii")
            + b'"/>'
            b"</rdf:li>"
            b"</rdf:Seq></Container:Directory>"
            b"</rdf:Description></rdf:RDF></x:xmpmeta>"
        )
        jpeg = _inject_xmp_into_jpeg(jpeg, xmp)

    # Samsung appends MotionPhoto_Data immediately before the MP4 ftyp atom and SEFT at EOF
    parts = [jpeg, b"MotionPhoto_Data", mp4_bytes]
    if include_seft:
        parts.append(b"\x00\x00\x00\x10SEFT")
    dest_jpg.write_bytes(b"".join(parts))


def _sync_source(client: TestClient, source_id: str) -> None:
    engine = SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    )
    engine.sync_sources(source_id=source_id)


def test_android_samsung_hevc_motion_photo_detect_transcode_and_cache_protection(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    if not find_tool("ffmpeg") or not find_tool("ffprobe"):
        pytest.skip("FFmpeg/ffprobe required for Motion Photo transcode verification")

    originals = tmp_path / "Originals" / "SamsungA57"
    originals.mkdir(parents=True)

    # Synthesize a real HEVC (H.265) + AAC MP4 like Samsung Galaxy A57 5G Motion Photos
    raw_hevc_mp4 = tmp_path / "embedded_hevc.mp4"
    assert _create_synthetic_video(raw_hevc_mp4, duration_sec=2.0, hevc=True, with_audio=True)
    src_vcodec, _ = _probe_video_codecs(raw_hevc_mp4)
    assert src_vcodec != "h264", (
        f"Expected non-H.264 source codec to test transcode, got {src_vcodec}"
    )

    motion_jpg = originals / "20261217_150821.jpg"
    _write_samsung_motion_photo(motion_jpg, raw_hevc_mp4.read_bytes(), include_xmp=True)
    original_hash = _sha256(motion_jpg)

    static_jpg = originals / "static_photo.jpg"
    static_jpg.write_bytes(_create_large_jpeg_bytes(seed=42))

    # Direct parser check
    parsed = detect_embedded_motion_photo(motion_jpg)
    assert parsed is not None
    assert parsed.offset_bytes > 130_000
    assert detect_embedded_motion_photo(static_jpg) is None

    # Register source & sync
    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "SamsungA57", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    source_id = src_resp.json()["id"]
    _sync_source(client, source_id)

    # Verify API metadata
    media_resp = client.get("/api/v1/media", headers=auth_headers)
    assert media_resp.status_code == 200
    by_name = {item["file_name"]: item for item in media_resp.json()["items"]}
    assert set(by_name.keys()) == {"20261217_150821.jpg", "static_photo.jpg"}

    motion_item = by_name["20261217_150821.jpg"]
    static_item = by_name["static_photo.jpg"]
    assert motion_item["motion_type"] == "android_motion"
    assert motion_item["has_motion_video"] is True
    assert static_item["has_motion_video"] is False

    # Original file must be strictly read-only
    assert _sha256(motion_jpg) == original_hash

    # Stream playable motion clip (must transcode HEVC -> browser-safe H.264 + AAC!)
    clip_resp = client.get(f"/api/v1/media/{motion_item['id']}/motion", headers=auth_headers)
    assert clip_resp.status_code == 200
    assert clip_resp.headers["content-type"] == "video/mp4"
    assert len(clip_resp.content) > 2_000

    # Verify cached file on disk is browser-safe H.264 + AAC
    previews_dir = client.app.state.config.video_previews_dir
    cached_clips = list(previews_dir.rglob("*_live.mp4"))
    assert len(cached_clips) == 1
    out_vcodec, out_acodec = _probe_video_codecs(cached_clips[0])
    assert out_vcodec == "h264"
    assert out_acodec == "aac"

    # Static photo must 404 on /motion
    static_resp = client.get(f"/api/v1/media/{static_item['id']}/motion", headers=auth_headers)
    assert static_resp.status_code == 404

    # Orphan cache cleanup must preserve referenced _live.mp4 while removing stray orphans
    stray_orphan = previews_dir / "ff" / "ff" / "stray_orphan_live.mp4"
    stray_orphan.parent.mkdir(parents=True, exist_ok=True)
    stray_orphan.write_bytes(b"orphan-data")

    cleanup = cleanup_orphan_cache(client.app.state.db, client.app.state.config)
    assert cleanup["removed_files"] >= 1
    assert not stray_orphan.exists()
    assert cached_clips[0].is_file()
    assert _sha256(motion_jpg) == original_hash


def test_apple_live_photo_pairing_hides_companion_and_group_safe_delete(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    if not find_tool("ffmpeg") or not find_tool("ffprobe"):
        pytest.skip("FFmpeg/ffprobe required for Apple Live Photo pairing test")

    originals = tmp_path / "Originals" / "iPhone15"
    originals.mkdir(parents=True)

    # Pair 1: Real Apple Live Photo (still + 2.0s companion .mov)
    live_still = originals / "IMG_1001.jpg"
    live_still.write_bytes(_create_large_jpeg_bytes(seed=101))
    live_mov = originals / "IMG_1001.mov"
    assert _create_synthetic_video(live_mov, duration_sec=2.0, hevc=False, with_audio=True)

    # Pair 2: Same stem, but 12.0s long video — must NOT be hidden as a Live companion!
    long_still = originals / "LONG_CLIP.jpg"
    long_still.write_bytes(_create_large_jpeg_bytes(seed=202))
    long_mov = originals / "LONG_CLIP.mov"
    assert _create_synthetic_video(long_mov, duration_sec=12.0, hevc=False, with_audio=False)

    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "iPhone15", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    source_id = src_resp.json()["id"]
    _sync_source(client, source_id)

    # Gallery must show 3 items (IMG_1001.mov is hidden as a Live Photo companion)
    media_resp = client.get("/api/v1/media", headers=auth_headers)
    assert media_resp.status_code == 200
    payload = media_resp.json()
    assert payload["total"] == 3
    by_name = {item["file_name"]: item for item in payload["items"]}
    assert set(by_name.keys()) == {"IMG_1001.jpg", "LONG_CLIP.jpg", "LONG_CLIP.mov"}

    live_item = by_name["IMG_1001.jpg"]
    assert live_item["motion_type"] == "apple_live"
    assert live_item["has_motion_video"] is True
    assert by_name["LONG_CLIP.jpg"]["has_motion_video"] is False
    assert by_name["LONG_CLIP.mov"]["media_type"] == "video"

    # Catalog & source stats must also exclude companion .mov
    status_resp = client.get("/api/v1/status", headers=auth_headers)
    assert status_resp.json()["catalog"]["media_count"] == 3
    sources_resp = client.get("/api/v1/sources", headers=auth_headers)
    assert sources_resp.json()[0]["media_count"] == 3

    # /motion streams playable H.264 MP4 derived from paired IMG_1001.mov
    clip_resp = client.get(f"/api/v1/media/{live_item['id']}/motion", headers=auth_headers)
    assert clip_resp.status_code == 200
    assert clip_resp.headers["content-type"] == "video/mp4"
    assert len(clip_resp.content) > 2_000

    # Switch safe delete mode to quarantine and delete IMG_1001.jpg -> BOTH still & .mov must move
    patch_resp = client.patch(
        "/api/v1/settings",
        headers=auth_headers,
        json={"safe_delete_mode": "quarantine"},
    )
    assert patch_resp.status_code == 200

    del_resp = client.post(
        f"/api/v1/media/{live_item['id']}/delete-original",
        headers=auth_headers,
        json={"confirm": True},
    )
    assert del_resp.status_code == 200

    assert not live_still.exists()
    assert not live_mov.exists()
    quarantined = list(client.app.state.config.quarantine_dir.rglob("*"))
    quarantined_names = {p.name for p in quarantined if p.is_file()}
    assert "IMG_1001.jpg" in quarantined_names
    assert "IMG_1001.mov" in quarantined_names

    # Unrelated long video and photo remain completely untouched
    assert long_still.is_file()
    assert long_mov.is_file()


def test_samsung_marker_without_xmp_and_existing_catalog_backfill(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    if not find_tool("ffmpeg"):
        pytest.skip("FFmpeg required for Samsung marker test")

    originals = tmp_path / "Originals" / "GalaxyLegacy"
    originals.mkdir(parents=True)

    clip = tmp_path / "short_h264.mp4"
    assert _create_synthetic_video(clip, duration_sec=1.5, hevc=False, with_audio=False)

    motion_jpg = originals / "legacy_samsung_motion.jpg"
    _write_samsung_motion_photo(
        motion_jpg,
        clip.read_bytes(),
        include_xmp=False,
        include_seft=True,
        seed=77,
    )
    static_jpg = originals / "ordinary_still.jpg"
    static_jpg.write_bytes(_create_large_jpeg_bytes(seed=88))

    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "GalaxyLegacy", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    source_id = src_resp.json()["id"]
    _sync_source(client, source_id)

    # Simulate an existing pre-v5 library where motion_type was NULL before upgrade
    with client.app.state.db.transaction() as conn:
        conn.execute(
            """
            UPDATE media_items
            SET motion_type = NULL,
                motion_offset_bytes = NULL,
                motion_length_bytes = NULL;
            """
        )

    # Re-sync unchanged files -> one-pass backfill must detect Motion Photo & mark static as 'none'
    _sync_source(client, source_id)

    with client.app.state.db.connection() as conn:
        rows = {
            str(r["file_name"]): str(r["motion_type"])
            for r in conn.execute("SELECT file_name, motion_type FROM media_items;").fetchall()
        }
    assert rows["legacy_samsung_motion.jpg"] == "android_motion"
    assert rows["ordinary_still.jpg"] == "none"
