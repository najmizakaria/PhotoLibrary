"""Metadata extraction, 5-level capture date waterfall, and sharded WebP thumbnailing."""

from .date_waterfall import ResolvedDate, resolve_capture_date
from .metadata import ExtractedMetadata, detect_optional_media_tools, extract_metadata
from .thumbnailer import ThumbnailResult, generate_thumbnails, thumbnail_relative_paths

__all__ = [
    "ExtractedMetadata",
    "ResolvedDate",
    "ThumbnailResult",
    "detect_optional_media_tools",
    "extract_metadata",
    "generate_thumbnails",
    "resolve_capture_date",
    "thumbnail_relative_paths",
]
