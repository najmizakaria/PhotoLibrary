"""FFmpeg video hover-scrub storyboard sprite and scene-change keyframe extraction."""

from __future__ import annotations

import io
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .tools import find_tool

SPRITE_FRAME_WIDTH = 240
SPRITE_FRAME_HEIGHT = 160
SPRITE_MAX_FRAMES = 10
KEYFRAME_MAX_COUNT = 12
KEYFRAME_MAX_EDGE = 640

_SHOWINFO_PTS_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")


@dataclass(frozen=True)
class VideoSpriteResult:
    relpath: str
    frame_count: int


@dataclass(frozen=True)
class ExtractedKeyframe:
    timestamp_ms: int
    relpath: str
    abs_path: Path


def _shard_prefix(media_id: str) -> str:
    clean = media_id.replace("-", "").lower()
    shard_a = clean[:2] if len(clean) >= 2 else "00"
    shard_b = clean[2:4] if len(clean) >= 4 else "00"
    return f"{shard_a}/{shard_b}/{media_id}"


def video_sprite_relative_path(media_id: str) -> str:
    return f"{_shard_prefix(media_id)}_sprite.webp"


def _extract_single_frame(
    ffmpeg: str, video_path: Path, timestamp_sec: float
) -> Image.Image | None:
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{max(0.0, timestamp_sec):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "-",
            ],
            capture_output=True,
            timeout=12,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            with Image.open(io.BytesIO(proc.stdout)) as frame:
                return frame.convert("RGB")
    except Exception:
        return None
    return None


def _center_crop_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Resize and center-crop `img` to exact `(target_w, target_h)` without stretching."""
    src_w, src_h = img.size
    if src_w <= 0 or src_h <= 0:
        return img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    scale = max(target_w / src_w, target_h / src_h)
    new_w = max(target_w, int(round(src_w * scale)))
    new_h = max(target_h, int(round(src_h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = max(0, (new_w - target_w) // 2)
    top = max(0, (new_h - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def generate_video_sprite(
    *,
    media_id: str,
    video_path: Path,
    duration_ms: int | None,
    video_previews_dir: Path,
    max_frames: int = SPRITE_MAX_FRAMES,
) -> VideoSpriteResult | None:
    """Create a horizontal WebP storyboard sprite strip for smooth gallery hover-scrubbing.

    Strictly read-only on `video_path`. Uses fast keyframe seeking across evenly spaced timestamps
    so even long 4K phone videos generate a 10-frame strip in ~0.5–1.5 seconds.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not video_path.is_file():
        return None

    dur_sec = max(0.0, (duration_ms or 0) / 1000.0)
    if dur_sec <= 0.5:
        timestamps = [0.0]
    else:
        frame_count = min(max_frames, max(4, int(round(dur_sec))))
        # Sample evenly from 5% to 95% of duration so first/last frames avoid black fade-ins
        start_s = min(0.5, dur_sec * 0.05)
        end_s = max(start_s, dur_sec * 0.95)
        if frame_count <= 1 or end_s <= start_s:
            timestamps = [start_s]
        else:
            step = (end_s - start_s) / (frame_count - 1)
            timestamps = [start_s + i * step for i in range(frame_count)]

    frames: list[Image.Image] = []
    for ts in timestamps:
        frame = _extract_single_frame(ffmpeg, video_path, ts)
        if frame is not None:
            frames.append(_center_crop_cover(frame, SPRITE_FRAME_WIDTH, SPRITE_FRAME_HEIGHT))

    if not frames:
        return None

    strip = Image.new("RGB", (SPRITE_FRAME_WIDTH * len(frames), SPRITE_FRAME_HEIGHT))
    for idx, tile in enumerate(frames):
        strip.paste(tile, (idx * SPRITE_FRAME_WIDTH, 0))

    relpath = video_sprite_relative_path(media_id)
    dest = video_previews_dir / relpath
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".webp.tmp")
    strip.save(tmp, format="WEBP", quality=76, method=4)
    tmp.replace(dest)
    return VideoSpriteResult(relpath=relpath, frame_count=len(frames))


def _detect_scene_timestamps_sec(
    ffmpeg: str,
    video_path: Path,
    *,
    scene_threshold: float = 0.28,
    max_candidates: int = 24,
) -> list[float]:
    """Run a lightweight FFmpeg scene-change filter pass to detect visual cut timestamps."""
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(video_path),
                "-vf",
                f"fps=2,select='gt(scene,{scene_threshold:.2f})',showinfo",
                "-fps_mode",
                "vfr",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return []

    found: list[float] = []
    for match in _SHOWINFO_PTS_RE.finditer(proc.stderr or ""):
        try:
            pts = float(match.group(1))
        except ValueError:
            continue
        if not found or abs(pts - found[-1]) >= 1.5:
            found.append(pts)
        if len(found) >= max_candidates:
            break
    return found


def extract_video_keyframes(
    *,
    media_id: str,
    video_path: Path,
    duration_ms: int | None,
    video_previews_dir: Path,
    max_keyframes: int = KEYFRAME_MAX_COUNT,
    scene_threshold: float = 0.28,
) -> list[ExtractedKeyframe]:
    """Extract timestamped scene-change + periodic fallback keyframes as WebP previews.

    Guarantees at least 1 keyframe (near start) and merges FFmpeg scene cuts with uniform
    periodic samples so both fast-cut videos and calm single-take clips are accurately searchable.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not video_path.is_file():
        return []

    dur_sec = max(0.0, (duration_ms or 0) / 1000.0)
    scene_ts = _detect_scene_timestamps_sec(
        ffmpeg,
        video_path,
        scene_threshold=scene_threshold,
    )

    # Always anchor near start + uniform periodic coverage
    candidates: list[float] = [min(0.5, dur_sec * 0.1) if dur_sec > 0 else 0.0]
    candidates.extend(scene_ts)

    if dur_sec >= 2.0:
        # Add periodic anchors so calm videos have coverage across their full timeline
        periodic_count = min(max_keyframes, max(3, int(dur_sec // 6) + 2))
        step = dur_sec / periodic_count
        for i in range(1, periodic_count):
            candidates.append(min(dur_sec - 0.1, i * step))

    # Deduplicate timestamps within min_gap seconds, keeping scene cuts prioritized
    min_gap = max(1.0, dur_sec / max(1, max_keyframes * 1.4)) if dur_sec > 4.0 else 0.75
    chosen: list[float] = []
    for ts in sorted(candidates):
        if ts < 0:
            continue
        if not chosen or (ts - chosen[-1]) >= min_gap:
            chosen.append(ts)

    # Downsample uniformly if over cap while preserving start & end
    if len(chosen) > max_keyframes:
        idxs = [
            int(round(i * (len(chosen) - 1) / (max_keyframes - 1))) for i in range(max_keyframes)
        ]
        chosen = [chosen[i] for i in dict.fromkeys(idxs)]

    prefix = _shard_prefix(media_id)
    results: list[ExtractedKeyframe] = []
    for ts in chosen:
        frame = _extract_single_frame(ffmpeg, video_path, ts)
        if frame is None:
            continue
        frame.thumbnail((KEYFRAME_MAX_EDGE, KEYFRAME_MAX_EDGE), Image.Resampling.LANCZOS)
        ts_ms = max(0, int(round(ts * 1000)))
        relpath = f"{prefix}_kf_{ts_ms}.webp"
        abs_path = video_previews_dir / relpath
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = abs_path.with_suffix(".webp.tmp")
        frame.save(tmp, format="WEBP", quality=80, method=4)
        tmp.replace(abs_path)
        results.append(ExtractedKeyframe(timestamp_ms=ts_ms, relpath=relpath, abs_path=abs_path))

    return results
