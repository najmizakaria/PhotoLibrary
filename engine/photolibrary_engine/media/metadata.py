"""Read-only photo (JPEG/PNG/HEIC/WebP/RAW) and video metadata extractor."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_AVAILABLE = True
except Exception:  # pragma: no cover - optional fallback
    HEIF_AVAILABLE = False

from .date_waterfall import (
    ResolvedDate,
    extract_mp4_mvhd_creation_and_duration,
    parse_iso_video_datetime,
    resolve_capture_date,
)
from .tools import find_tool

# Standard EXIF tag IDs
_TAG_MAKE = 271
_TAG_MODEL = 272
_TAG_ORIENTATION = 274
_TAG_DATETIME = 306
_TAG_EXIF_IFD = 34665
_TAG_GPS_IFD = 34853

# EXIF Sub-IFD tag IDs
_EXIF_EXPOSURE_TIME = 33434
_EXIF_FNUMBER = 33437
_EXIF_ISO = 34855
_EXIF_DATETIME_ORIGINAL = 36867
_EXIF_DATETIME_DIGITIZED = 36868
_EXIF_OFFSET_TIME = 36880
_EXIF_OFFSET_TIME_ORIGINAL = 36881
_EXIF_FOCAL_LENGTH = 37386
_EXIF_LENS_MODEL = 42036

_ISO6709_RE = re.compile(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class ExtractedMetadata:
    width: int | None = None
    height: int | None = None
    orientation: int = 1
    duration_ms: int | None = None
    captured_at_utc: str = ""
    captured_tz_offset: str | None = None
    date_source: str = "mtime"
    gps_lat: float | None = None
    gps_lon: float | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    lens_model: str | None = None
    iso: int | None = None
    aperture: float | None = None
    shutter_speed: str | None = None
    focal_length: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    fps: float | None = None
    raw_exif: dict[str, Any] = field(default_factory=dict)


def detect_optional_media_tools() -> dict[str, bool]:
    """Check whether optional CLI helpers (`exiftool`, `ffmpeg`, `ffprobe`) are installed."""
    return {
        "heif_pillow": HEIF_AVAILABLE,
        "exiftool": find_tool("exiftool") is not None,
        "ffmpeg": find_tool("ffmpeg") is not None,
        "ffprobe": find_tool("ffprobe") is not None,
    }


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, tuple) and len(value) == 2 and value[1]:
            return float(value[0]) / float(value[1])
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _format_shutter_speed(exposure_time: Any) -> str | None:
    val = _to_float(exposure_time)
    if val is None or val <= 0:
        return None
    if val >= 1.0:
        return f"{val:.1f}s".rstrip("0").rstrip(".")
    denom = round(1.0 / val)
    return f"1/{denom}s" if denom > 0 else f"{val:.4f}s"


def _dms_to_decimal(dms: Any, ref: Any) -> float | None:
    if not isinstance(dms, (list, tuple)) or len(dms) != 3:
        return None
    deg = _to_float(dms[0])
    minutes = _to_float(dms[1])
    seconds = _to_float(dms[2])
    if deg is None or minutes is None or seconds is None:
        return None
    decimal = deg + (minutes / 60.0) + (seconds / 3600.0)
    ref_str = str(ref or "").strip().upper()
    if ref_str in ("S", "W"):
        decimal = -abs(decimal)
    return round(decimal, 6)


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\x00", "").strip()
    return text or None


def _extract_photo_metadata(file_path: Path, mtime_ns: int) -> ExtractedMetadata:
    width: int | None = None
    height: int | None = None
    orientation = 1
    camera_make: str | None = None
    camera_model: str | None = None
    lens_model: str | None = None
    iso: int | None = None
    aperture: float | None = None
    shutter_speed: str | None = None
    focal_length: float | None = None
    gps_lat: float | None = None
    gps_lon: float | None = None
    exif_dt: str | None = None
    exif_offset: str | None = None
    raw_summary: dict[str, Any] = {}

    try:
        with Image.open(file_path) as img:
            width, height = img.size
            exif = img.getexif()
            if exif:
                orientation = int(exif.get(_TAG_ORIENTATION, 1) or 1)
                camera_make = _clean_str(exif.get(_TAG_MAKE))
                camera_model = _clean_str(exif.get(_TAG_MODEL))
                exif_dt = _clean_str(exif.get(_TAG_DATETIME))

                exif_ifd = exif.get_ifd(_TAG_EXIF_IFD)
                if isinstance(exif_ifd, dict):
                    dt_orig = _clean_str(exif_ifd.get(_EXIF_DATETIME_ORIGINAL))
                    dt_dig = _clean_str(exif_ifd.get(_EXIF_DATETIME_DIGITIZED))
                    if dt_orig:
                        exif_dt = dt_orig
                    elif dt_dig:
                        exif_dt = dt_dig

                    exif_offset = _clean_str(
                        exif_ifd.get(_EXIF_OFFSET_TIME_ORIGINAL)
                        or exif_ifd.get(_EXIF_OFFSET_TIME)
                    )
                    lens_model = _clean_str(exif_ifd.get(_EXIF_LENS_MODEL))

                    raw_iso = exif_ifd.get(_EXIF_ISO)
                    if isinstance(raw_iso, (list, tuple)) and raw_iso:
                        raw_iso = raw_iso[0]
                    if raw_iso is not None:
                        try:
                            iso = int(raw_iso)
                        except (TypeError, ValueError):
                            iso = None

                    fnum = _to_float(exif_ifd.get(_EXIF_FNUMBER))
                    if fnum is not None:
                        aperture = round(fnum, 2)

                    shutter_speed = _format_shutter_speed(exif_ifd.get(_EXIF_EXPOSURE_TIME))

                    focal = _to_float(exif_ifd.get(_EXIF_FOCAL_LENGTH))
                    if focal is not None:
                        focal_length = round(focal, 1)

                gps_ifd = exif.get_ifd(_TAG_GPS_IFD)
                if isinstance(gps_ifd, dict):
                    gps_named = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
                    gps_lat = _dms_to_decimal(
                        gps_named.get("GPSLatitude"),
                        gps_named.get("GPSLatitudeRef"),
                    )
                    gps_lon = _dms_to_decimal(
                        gps_named.get("GPSLongitude"),
                        gps_named.get("GPSLongitudeRef"),
                    )

                for key in (camera_make, camera_model, lens_model):
                    if key:
                        raw_summary["camera"] = " ".join(
                            part for part in (camera_make, camera_model) if part
                        )
                        break

        # Swap stored display dimensions if EXIF orientation rotates 90/270 degrees
        if orientation in (5, 6, 7, 8) and width is not None and height is not None:
            width, height = height, width
    except Exception:
        # RAW or malformed files still fall through cleanly to date waterfall
        pass

    resolved = resolve_capture_date(
        file_path=file_path,
        mtime_ns=mtime_ns,
        exif_datetime=exif_dt,
        exif_offset=exif_offset,
    )
    return ExtractedMetadata(
        width=width,
        height=height,
        orientation=orientation,
        captured_at_utc=resolved.captured_at_utc,
        captured_tz_offset=resolved.tz_offset,
        date_source=resolved.date_source,
        gps_lat=gps_lat,
        gps_lon=gps_lon,
        camera_make=camera_make,
        camera_model=camera_model,
        lens_model=lens_model,
        iso=iso,
        aperture=aperture,
        shutter_speed=shutter_speed,
        focal_length=focal_length,
        raw_exif=raw_summary,
    )


def _probe_video_with_ffprobe(file_path: Path) -> dict[str, Any] | None:
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return json.loads(proc.stdout)
    except Exception:
        return None
    return None


def _extract_video_metadata(file_path: Path, mtime_ns: int) -> ExtractedMetadata:
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    fps: float | None = None
    gps_lat: float | None = None
    gps_lon: float | None = None
    video_date: ResolvedDate | None = None

    probed = _probe_video_with_ffprobe(file_path)
    if probed:
        fmt = probed.get("format") or {}
        raw_dur = _to_float(fmt.get("duration"))
        if raw_dur is not None and raw_dur >= 0:
            duration_ms = int(raw_dur * 1000)

        tags = fmt.get("tags") or {}
        creation_tag = (
            tags.get("com.apple.quicktime.creationdate")
            or tags.get("creation_time")
            or tags.get("date")
        )
        video_date = parse_iso_video_datetime(creation_tag)

        loc_tag = tags.get("location") or tags.get("com.apple.quicktime.location.ISO6709")
        if isinstance(loc_tag, str):
            match = _ISO6709_RE.match(loc_tag.strip())
            if match:
                gps_lat = round(float(match.group(1)), 6)
                gps_lon = round(float(match.group(2)), 6)

        for stream in probed.get("streams") or []:
            codec_type = stream.get("codec_type")
            if codec_type == "video" and video_codec is None:
                video_codec = _clean_str(stream.get("codec_name"))
                width = int(stream["width"]) if stream.get("width") else None
                height = int(stream["height"]) if stream.get("height") else None
                rate_str = stream.get("avg_frame_rate") or stream.get("r_frame_rate")
                if isinstance(rate_str, str) and "/" in rate_str:
                    num, den = rate_str.split("/", 1)
                    try:
                        if float(den) > 0:
                            fps = round(float(num) / float(den), 2)
                    except ValueError:
                        pass
            elif codec_type == "audio" and audio_codec is None:
                audio_codec = _clean_str(stream.get("codec_name"))
    else:
        # Pure-Python MP4/MOV container fallback when ffprobe is not installed
        video_date, duration_ms = extract_mp4_mvhd_creation_and_duration(file_path)

    resolved = resolve_capture_date(
        file_path=file_path,
        mtime_ns=mtime_ns,
        video_date=video_date,
    )
    return ExtractedMetadata(
        width=width,
        height=height,
        duration_ms=duration_ms,
        captured_at_utc=resolved.captured_at_utc,
        captured_tz_offset=resolved.tz_offset,
        date_source=resolved.date_source,
        gps_lat=gps_lat,
        gps_lon=gps_lon,
        video_codec=video_codec,
        audio_codec=audio_codec,
        fps=fps,
    )


def extract_metadata(file_path: Path, media_type: str, mtime_ns: int) -> ExtractedMetadata:
    """Extract photo or video metadata strictly read-only."""
    if media_type == "video":
        return _extract_video_metadata(file_path, mtime_ns)
    return _extract_photo_metadata(file_path, mtime_ns)
