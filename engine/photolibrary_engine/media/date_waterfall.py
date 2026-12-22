"""5-level capture date resolution waterfall (EXIF -> video -> sidecar -> filename -> mtime)."""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

DateSource = Literal["exif", "video", "sidecar", "filename", "mtime"]

_MAC_EPOCH_DELTA_SECONDS = 2082844800  # Seconds between 1904-01-01 and 1970-01-01

# Ordered from most specific (date+time) to date-only patterns
_FILENAME_DATETIME_PATTERNS: list[re.Pattern[str]] = [
    # IMG_20251214_183022, PXL_20251214_102233444, VID_20251214_183022
    re.compile(
        r"(?<!\d)(?P<y>(?:19|20)\d{2})(?P<m>0[1-9]|1[0-2])(?P<d>0[1-9]|[12]\d|3[01])"
        r"[_-](?P<H>[01]\d|2[0-3])(?P<M>[0-5]\d)(?P<S>[0-5]\d)(?!\d)"
    ),
    # 2025-12-14 18.30.22, Screenshot_2025-12-14-18-30-22, 2025_12_14_18_30_22
    re.compile(
        r"(?<!\d)(?P<y>(?:19|20)\d{2})[-_.](?P<m>0[1-9]|1[0-2])[-_.](?P<d>0[1-9]|[12]\d|3[01])"
        r"[T _-](?P<H>[01]\d|2[0-3])[-_.:](?P<M>[0-5]\d)[-_.:](?P<S>[0-5]\d)(?!\d)"
    ),
]

_FILENAME_DATE_ONLY_PATTERNS: list[re.Pattern[str]] = [
    # WhatsApp / Telegram: IMG-20251214-WA0012, VID-20250501-WA0003
    re.compile(
        r"(?<!\d)(?P<y>(?:19|20)\d{2})[-_.]?(?P<m>0[1-9]|1[0-2])[-_.]?(?P<d>0[1-9]|[12]\d|3[01])(?!\d)"
    ),
]

_XMP_DATE_RE = re.compile(
    r"(?:xmp:CreateDate|photoshop:DateCreated|exif:DateTimeOriginal)[\s=>\"']+"
    r"(?P<dt>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
)


@dataclass(frozen=True)
class ResolvedDate:
    captured_at_utc: str
    tz_offset: str | None
    date_source: DateSource


def _parse_tz_offset(offset_str: str | None) -> tuple[timezone | None, str | None]:
    if not offset_str:
        return None, None
    cleaned = offset_str.strip()
    if cleaned.upper() == "Z":
        return UTC, "+00:00"
    match = re.match(r"^([+-])(\d{2}):?(\d{2})$", cleaned)
    if not match:
        return None, None
    sign = 1 if match.group(1) == "+" else -1
    hours = int(match.group(2))
    minutes = int(match.group(3))
    if hours > 23 or minutes > 59:
        return None, None
    delta = timedelta(hours=hours, minutes=minutes) * sign
    canonical = f"{match.group(1)}{hours:02d}:{minutes:02d}"
    return timezone(delta), canonical


def parse_exif_datetime(
    raw_datetime: str | None,
    raw_offset: str | None = None,
) -> ResolvedDate | None:
    """Parse EXIF `'YYYY:MM:DD HH:MM:SS'` (plus optional offset) into UTC ISO-8601."""
    if not raw_datetime:
        return None
    cleaned = raw_datetime.strip().replace("\x00", "")
    if not cleaned or cleaned.startswith("0000:00:00"):
        return None

    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            naive = datetime.strptime(cleaned[:19], fmt)
            break
        except ValueError:
            continue
    else:
        return None

    tz, canonical_offset = _parse_tz_offset(raw_offset)
    if tz is not None:
        aware = naive.replace(tzinfo=tz).astimezone(UTC)
        return ResolvedDate(
            captured_at_utc=aware.isoformat(),
            tz_offset=canonical_offset,
            date_source="exif",
        )

    # Without explicit EXIF offset, treat camera clock consistently as UTC for stable sorting
    aware = naive.replace(tzinfo=UTC)
    return ResolvedDate(
        captured_at_utc=aware.isoformat(),
        tz_offset=None,
        date_source="exif",
    )


def parse_iso_video_datetime(raw_iso: str | None) -> ResolvedDate | None:
    """Parse ISO-8601 video container creation timestamp into UTC."""
    if not raw_iso:
        return None
    cleaned = raw_iso.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.year < 1971 or parsed.year > 2100:
        return None

    tz_offset: str | None = None
    if parsed.tzinfo is not None:
        offset = parsed.utcoffset()
        if offset is not None:
            total_mins = int(offset.total_seconds() // 60)
            sign = "+" if total_mins >= 0 else "-"
            hh, mm = divmod(abs(total_mins), 60)
            tz_offset = f"{sign}{hh:02d}:{mm:02d}"
        utc_dt = parsed.astimezone(UTC)
    else:
        utc_dt = parsed.replace(tzinfo=UTC)

    return ResolvedDate(
        captured_at_utc=utc_dt.isoformat(),
        tz_offset=tz_offset,
        date_source="video",
    )


def extract_mp4_mvhd_creation_and_duration(
    file_path: Path,
) -> tuple[ResolvedDate | None, int | None]:
    """Pure-Python ISO BMFF / QuickTime `moov -> mvhd` reader (works without ffprobe)."""
    try:
        file_size = file_path.stat().st_size
        with file_path.open("rb") as fh:
            pos = 0
            while pos + 8 <= file_size:
                fh.seek(pos)
                header = fh.read(8)
                if len(header) < 8:
                    break
                box_size, box_type = struct.unpack(">I4s", header)
                header_len = 8
                if box_size == 1:
                    ext_size = fh.read(8)
                    if len(ext_size) < 8:
                        break
                    box_size = struct.unpack(">Q", ext_size)[0]
                    header_len = 16
                elif box_size == 0:
                    box_size = file_size - pos

                if box_size < header_len or pos + box_size > file_size:
                    break

                if box_type == b"moov":
                    return _parse_mvhd_inside_moov(fh, pos + header_len, pos + box_size)
                pos += box_size
    except OSError:
        return None, None
    return None, None


def _parse_mvhd_inside_moov(
    fh,  # type: ignore[no-untyped-def]
    start: int,
    end: int,
) -> tuple[ResolvedDate | None, int | None]:
    pos = start
    while pos + 8 <= end:
        fh.seek(pos)
        header = fh.read(8)
        if len(header) < 8:
            break
        box_size, box_type = struct.unpack(">I4s", header)
        if box_size < 8 or pos + box_size > end:
            break
        if box_type == b"mvhd":
            data = fh.read(min(box_size - 8, 36))
            if len(data) < 20:
                return None, None
            version = data[0]
            if version == 0 and len(data) >= 20:
                creation_mac, _mod, timescale, duration = struct.unpack(">IIII", data[4:20])
            elif version == 1 and len(data) >= 32:
                creation_mac, _mod, timescale, duration = struct.unpack(">QQIQ", data[4:32])
            else:
                return None, None

            duration_ms = (
                int((duration / timescale) * 1000) if timescale > 0 and duration > 0 else None
            )
            resolved_date: ResolvedDate | None = None
            if creation_mac > _MAC_EPOCH_DELTA_SECONDS:
                unix_ts = creation_mac - _MAC_EPOCH_DELTA_SECONDS
                dt = datetime.fromtimestamp(unix_ts, tz=UTC)
                if 1971 <= dt.year <= 2100:
                    resolved_date = ResolvedDate(
                        captured_at_utc=dt.isoformat(),
                        tz_offset="+00:00",
                        date_source="video",
                    )
            return resolved_date, duration_ms
        pos += box_size
    return None, None


def parse_sidecar_datetime(file_path: Path) -> ResolvedDate | None:
    """Check optional Google Takeout `.json` or `.xmp` companion sidecars read-only."""
    json_candidates = [
        file_path.with_name(f"{file_path.name}.json"),
        file_path.with_suffix(".json"),
    ]
    for candidate in json_candidates:
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                taken = data.get("photoTakenTime") or data.get("creationTime")
                if isinstance(taken, dict) and taken.get("timestamp"):
                    ts = int(taken["timestamp"])
                    dt = datetime.fromtimestamp(ts, tz=UTC)
                    return ResolvedDate(
                        captured_at_utc=dt.isoformat(),
                        tz_offset="+00:00",
                        date_source="sidecar",
                    )
            except Exception:
                pass

    xmp_candidates = [
        file_path.with_name(f"{file_path.name}.xmp"),
        file_path.with_suffix(".xmp"),
    ]
    for candidate in xmp_candidates:
        if candidate.is_file():
            try:
                content = candidate.read_text(encoding="utf-8", errors="ignore")
                match = _XMP_DATE_RE.search(content)
                if match:
                    parsed = parse_iso_video_datetime(match.group("dt"))
                    if parsed is not None:
                        return ResolvedDate(
                            captured_at_utc=parsed.captured_at_utc,
                            tz_offset=parsed.tz_offset,
                            date_source="sidecar",
                        )
            except Exception:
                pass

    return None


def parse_filename_datetime(file_name: str) -> ResolvedDate | None:
    """Extract capture timestamp from common camera, phone, and WhatsApp filenames."""
    stem = Path(file_name).stem
    for pattern in _FILENAME_DATETIME_PATTERNS:
        match = pattern.search(stem)
        if match:
            try:
                dt = datetime(
                    int(match.group("y")),
                    int(match.group("m")),
                    int(match.group("d")),
                    int(match.group("H")),
                    int(match.group("M")),
                    int(match.group("S")),
                    tzinfo=UTC,
                )
                return ResolvedDate(
                    captured_at_utc=dt.isoformat(),
                    tz_offset=None,
                    date_source="filename",
                )
            except ValueError:
                continue

    for pattern in _FILENAME_DATE_ONLY_PATTERNS:
        match = pattern.search(stem)
        if match:
            try:
                dt = datetime(
                    int(match.group("y")),
                    int(match.group("m")),
                    int(match.group("d")),
                    12,
                    0,
                    0,
                    tzinfo=UTC,
                )
                return ResolvedDate(
                    captured_at_utc=dt.isoformat(),
                    tz_offset=None,
                    date_source="filename",
                )
            except ValueError:
                continue

    return None


def resolve_capture_date(
    *,
    file_path: Path,
    mtime_ns: int,
    exif_datetime: str | None = None,
    exif_offset: str | None = None,
    video_date: ResolvedDate | None = None,
) -> ResolvedDate:
    """Run the full 5-level capture date waterfall and always return a valid UTC timestamp."""
    from_exif = parse_exif_datetime(exif_datetime, exif_offset)
    if from_exif is not None:
        return from_exif

    if video_date is not None:
        return video_date

    from_sidecar = parse_sidecar_datetime(file_path)
    if from_sidecar is not None:
        return from_sidecar

    from_filename = parse_filename_datetime(file_path.name)
    if from_filename is not None:
        return from_filename

    mtime_dt = datetime.fromtimestamp(mtime_ns / 1_000_000_000, tz=UTC)
    return ResolvedDate(
        captured_at_utc=mtime_dt.isoformat(),
        tz_offset="+00:00",
        date_source="mtime",
    )
