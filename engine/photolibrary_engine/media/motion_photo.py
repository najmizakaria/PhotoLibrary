"""Read-only Android/Samsung Motion Photo detection and browser-safe Live/Motion clip builder."""

from __future__ import annotations

import json
import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .tools import find_tool

# Skip tiny icons/thumbnails quickly; real Motion Photos always exceed 120 KB
_MIN_MOTION_FILE_BYTES = 120_000
# Read at most 256 KB from file header for XMP inspection
_XMP_HEAD_SCAN_BYTES = 262_144

_XMP_BLOCK_RE = re.compile(rb"<x:xmpmeta\b.*?</x:xmpmeta>", re.DOTALL)
_GCAM_MOTION_RE = re.compile(rb'GCamera:MotionPhoto\s*=\s*["\']1["\']')
_GCAM_MICRO_RE = re.compile(rb'GCamera:MicroVideo\s*=\s*["\']1["\']')
_MICRO_OFFSET_RE = re.compile(rb'GCamera:MicroVideoOffset\s*=\s*["\'](\d+)["\']')
_ITEM_BLOCK_RE = re.compile(
    rb"<Container:Item\b[^>]*/>|<Container:Item\b.*?</Container:Item>",
    re.DOTALL,
)
_MOTION_SEMANTIC_RE = re.compile(rb'Item:Semantic\s*=\s*["\']MotionPhoto["\']')
_VIDEO_MIME_RE = re.compile(rb'Item:Mime\s*=\s*["\']video/(?:mp4|quicktime)["\']', re.IGNORECASE)
_ITEM_LENGTH_RE = re.compile(rb'Item:Length\s*=\s*["\'](\d+)["\']')


@dataclass(frozen=True)
class EmbeddedMotionInfo:
    offset_bytes: int
    length_bytes: int


def _is_valid_mp4_ftyp_at(data: bytes, offset: int) -> bool:
    if offset < 0 or offset + 12 > len(data):
        return False
    box_size = struct.unpack(">I", data[offset : offset + 4])[0]
    return data[offset + 4 : offset + 8] == b"ftyp" and 12 <= box_size <= 128


def _find_ftyp_near(data: bytes, approx_offset: int, window: int = 2048) -> int | None:
    lo = max(4, approx_offset - window)
    hi = min(len(data), approx_offset + window)
    idx = data.find(b"ftyp", lo, hi)
    while idx != -1:
        cand = idx - 4
        if _is_valid_mp4_ftyp_at(data, cand):
            return cand
        idx = data.find(b"ftyp", idx + 4, hi)
    return None


def detect_embedded_motion_photo(file_path: Path) -> EmbeddedMotionInfo | None:
    """Detect Android/Samsung/Pixel embedded MP4 motion payload strictly read-only.

    Supports:
    1. Standard Android/Google/Samsung XMP `GCamera:MotionPhoto="1"` + `Container:Directory`
       (`Item:Semantic="MotionPhoto"`, `Item:Length="..."`)
    2. Legacy Google Pixel XMP `GCamera:MicroVideo="1"` + `GCamera:MicroVideoOffset="..."`
    3. Samsung `MotionPhoto_Data` marker (with or without `SEFT` trailer)
    """
    try:
        ext = file_path.suffix.lower()
        if ext not in (".jpg", ".jpeg", ".heic", ".heif"):
            return None
        file_size = file_path.stat().st_size
        if file_size < _MIN_MOTION_FILE_BYTES or file_size > 80 * 1024 * 1024:
            return None

        # Quick header sniff first so ordinary static photos never read the whole file
        with file_path.open("rb") as fh:
            head = fh.read(_XMP_HEAD_SCAN_BYTES)
            # Also peek tail for Samsung SEFT trailer if header had no XMP motion flag
            has_xmp_motion = bool(
                _GCAM_MOTION_RE.search(head)
                or _GCAM_MICRO_RE.search(head)
                or b"MotionPhoto_Data" in head
            )
            has_seft_tail = False
            if not has_xmp_motion:
                fh.seek(max(0, file_size - 4096))
                tail = fh.read(4096)
                has_seft_tail = b"SEFT" in tail or b"MotionPhoto_Data" in tail

        if not has_xmp_motion and not has_seft_tail:
            return None

        data = file_path.read_bytes()
    except OSError:
        return None

    total = len(data)

    # 1. Standard Android / Samsung / Pixel XMP Container:Directory
    xmp_match = _XMP_BLOCK_RE.search(data[:_XMP_HEAD_SCAN_BYTES])
    if xmp_match:
        xmp = xmp_match.group(0)
        if _GCAM_MOTION_RE.search(xmp):
            for item_match in _ITEM_BLOCK_RE.finditer(xmp):
                block = item_match.group(0)
                if _MOTION_SEMANTIC_RE.search(block) or _VIDEO_MIME_RE.search(block):
                    len_m = _ITEM_LENGTH_RE.search(block)
                    if len_m:
                        mp4_len = int(len_m.group(1))
                        if 8_192 <= mp4_len < total:
                            approx = total - mp4_len
                            exact = _find_ftyp_near(data, approx, window=4096)
                            if exact is not None:
                                return EmbeddedMotionInfo(
                                    offset_bytes=exact,
                                    length_bytes=total - exact,
                                )
        # 2. Legacy Pixel MicroVideoOffset
        if _GCAM_MICRO_RE.search(xmp):
            off_m = _MICRO_OFFSET_RE.search(xmp)
            if off_m:
                mp4_len = int(off_m.group(1))
                if 8_192 <= mp4_len < total:
                    approx = total - mp4_len
                    exact = _find_ftyp_near(data, approx, window=4096)
                    if exact is not None:
                        return EmbeddedMotionInfo(
                            offset_bytes=exact,
                            length_bytes=total - exact,
                        )

    # 3. Samsung MotionPhoto_Data marker fallback
    marker_idx = data.find(b"MotionPhoto_Data")
    if marker_idx != -1:
        exact = _find_ftyp_near(data, marker_idx + 16, window=256)
        if exact is not None and total - exact >= 8_192:
            return EmbeddedMotionInfo(offset_bytes=exact, length_bytes=total - exact)

    return None


def motion_clip_relative_path(media_id: str) -> str:
    clean = media_id.replace("-", "").lower()
    shard_a = clean[:2] if len(clean) >= 2 else "00"
    shard_b = clean[2:4] if len(clean) >= 4 else "00"
    return f"{shard_a}/{shard_b}/{media_id}_live.mp4"


def _probe_codecs(ffprobe: str | None, video_path: Path) -> tuple[str | None, str | None]:
    if not ffprobe:
        return None, None
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_streams",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None, None
        parsed = json.loads(proc.stdout)
        v_codec: str | None = None
        a_codec: str | None = None
        for stream in parsed.get("streams") or []:
            ctype = stream.get("codec_type")
            cname = str(stream.get("codec_name") or "").lower()
            if ctype == "video" and v_codec is None:
                v_codec = cname
            elif ctype == "audio" and a_codec is None:
                a_codec = cname
        return v_codec, a_codec
    except Exception:
        return None, None


def _transcode_or_remux_to_h264(src_video: Path, dest_mp4: Path) -> bool:
    """Produce a universally browser-playable H.264/AAC MP4 (fast remux if already H.264)."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return False
    ffprobe = find_tool("ffprobe")
    v_codec, a_codec = _probe_codecs(ffprobe, src_video)

    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = dest_mp4.with_name(f"{dest_mp4.stem}.tmp.mp4")

    # Fast lossless remux when source is already H.264 + AAC/silent
    already_browser_safe = v_codec == "h264" and (a_codec in (None, "", "aac"))
    if already_browser_safe:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_video),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(tmp_mp4),
        ]
    else:
        # Transcode HEVC/H.265 or QuickTime streams into smooth Chrome/Edge-safe H.264 + AAC
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_video),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(tmp_mp4),
        ]

    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=45, check=False)
        if proc.returncode == 0 and tmp_mp4.is_file() and tmp_mp4.stat().st_size > 0:
            tmp_mp4.replace(dest_mp4)
            return True
    except Exception:
        pass
    finally:
        tmp_mp4.unlink(missing_ok=True)
    return False


def build_playable_motion_clip(
    *,
    media_id: str,
    motion_type: str,
    original_path: Path,
    video_previews_dir: Path,
    offset_bytes: int | None = None,
    length_bytes: int | None = None,
    companion_video_path: Path | None = None,
) -> str | None:
    """Create a cached browser-safe H.264/AAC MP4 for either Apple Live or Android Motion Photo."""
    relpath = motion_clip_relative_path(media_id)
    dest_mp4 = video_previews_dir / relpath
    if dest_mp4.is_file() and dest_mp4.stat().st_size > 0:
        return relpath

    if motion_type == "apple_live":
        if companion_video_path is None or not companion_video_path.is_file():
            return None
        ok = _transcode_or_remux_to_h264(companion_video_path, dest_mp4)
        return relpath if ok else None

    if motion_type == "android_motion":
        if not original_path.is_file() or offset_bytes is None or offset_bytes < 0:
            return None
        with tempfile.TemporaryDirectory(prefix="pl_motion_") as td:
            raw_mp4 = Path(td) / "embedded.mp4"
            with original_path.open("rb") as fh:
                fh.seek(offset_bytes)
                chunk = fh.read(length_bytes) if length_bytes else fh.read()
            if len(chunk) < 1024:
                return None
            raw_mp4.write_bytes(chunk)
            ok = _transcode_or_remux_to_h264(raw_mp4, dest_mp4)
            return relpath if ok else None

    return None
