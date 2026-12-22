"""2-level hex-sharded WebP thumbnail generator (strictly read-only on originals)."""

from __future__ import annotations

import base64
import io
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat

from .tools import find_tool

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

SM_MAX_EDGE = 360
MD_MAX_EDGE = 1440


@dataclass(frozen=True)
class ThumbnailResult:
    sm_relpath: str | None
    md_relpath: str | None
    placeholder_data_uri: str | None
    blur_score: float | None
    phash: str | None
    status: str  # 'done' | 'skipped' | 'failed'
    error: str | None = None


def thumbnail_relative_paths(media_id: str) -> tuple[str, str]:
    """Return 2-level hex-sharded relative paths for `_sm.webp` and `_md.webp`."""
    clean = media_id.replace("-", "").lower()
    shard_a = clean[:2] if len(clean) >= 2 else "00"
    shard_b = clean[2:4] if len(clean) >= 4 else "00"
    prefix = f"{shard_a}/{shard_b}/{media_id}"
    return f"{prefix}_sm.webp", f"{prefix}_md.webp"


def compute_dhash(img_rgb: Image.Image) -> str:
    """Compute a 64-bit perceptual difference hash (16 hex chars) for near-duplicate grouping."""
    gray = img_rgb.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    if hasattr(gray, "get_flattened_data"):
        pixels = list(gray.get_flattened_data())
    else:
        pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        row_offset = row * 9
        for col in range(8):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def _compute_blur_score(img_rgb: Image.Image) -> float:
    """Fast edge-energy sharpness heuristic using pure Pillow."""
    sample = img_rgb.copy()
    sample.thumbnail((256, 256), Image.Resampling.BILINEAR)
    gray = sample.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES)
    stat = ImageStat.Stat(edges)
    return round(float(stat.var[0]), 2) if stat.var else 0.0


def _encode_micro_placeholder(img_rgb: Image.Image) -> str:
    """Create a tiny ~150-byte WebP blur placeholder data URI for instant grid paint."""
    micro = img_rgb.copy()
    micro.thumbnail((20, 20), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    micro.save(buf, format="WEBP", quality=35, method=2)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/webp;base64,{b64}"


def _write_resized_webp(img: Image.Image, max_edge: int, dest: Path, quality: int) -> None:
    resized = img.copy()
    resized.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = dest.with_suffix(".webp.tmp")
    resized.save(tmp_dest, format="WEBP", quality=quality, method=4)
    tmp_dest.replace(dest)


def _extract_video_poster_image(file_path: Path) -> Image.Image | None:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return None

    for seek_sec in ("1", "0"):
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    seek_sec,
                    "-i",
                    str(file_path),
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "png",
                    "-",
                ],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                with Image.open(io.BytesIO(proc.stdout)) as frame:
                    return frame.convert("RGB")
        except Exception:
            continue
    return None


def generate_thumbnails(
    *,
    media_id: str,
    file_path: Path,
    media_type: str,
    thumbnails_dir: Path,
) -> ThumbnailResult:
    """Generate sharded `_sm.webp` & `_md.webp` thumbnails into Cache without altering originals."""
    sm_rel, md_rel = thumbnail_relative_paths(media_id)
    sm_abs = thumbnails_dir / sm_rel
    md_abs = thumbnails_dir / md_rel

    try:
        if media_type == "video":
            poster = _extract_video_poster_image(file_path)
            if poster is None:
                return ThumbnailResult(
                    sm_relpath=None,
                    md_relpath=None,
                    placeholder_data_uri=None,
                    blur_score=None,
                    phash=None,
                    status="skipped",
                    error="ffmpeg not available for video poster generation",
                )
            working = poster
        else:
            with Image.open(file_path) as raw_img:
                transposed = ImageOps.exif_transpose(raw_img)
                if transposed.mode in ("RGBA", "LA", "P"):
                    # Preserve clean white/dark composite or RGB for WebP compatibility
                    working = transposed.convert("RGBA")
                else:
                    working = transposed.convert("RGB")

        rgb_for_metrics = working.convert("RGB")
        _write_resized_webp(working, SM_MAX_EDGE, sm_abs, quality=78)
        _write_resized_webp(working, MD_MAX_EDGE, md_abs, quality=84)
        placeholder = _encode_micro_placeholder(rgb_for_metrics)
        blur_score = _compute_blur_score(rgb_for_metrics)
        phash = compute_dhash(rgb_for_metrics) if media_type == "photo" else None

        return ThumbnailResult(
            sm_relpath=sm_rel,
            md_relpath=md_rel,
            placeholder_data_uri=placeholder,
            blur_score=blur_score,
            phash=phash,
            status="done",
        )
    except Exception as exc:
        return ThumbnailResult(
            sm_relpath=None,
            md_relpath=None,
            placeholder_data_uri=None,
            blur_score=None,
            phash=None,
            status="failed",
            error=str(exc),
        )
