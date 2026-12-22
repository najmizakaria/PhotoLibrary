"""Metadata extraction, 5-level capture date waterfall, and sharded WebP thumbnailing."""

from .date_waterfall import ResolvedDate, resolve_capture_date
from .geocoder import GeoLocation, format_geo_text, reverse_geocode_coords
from .metadata import ExtractedMetadata, detect_optional_media_tools, extract_metadata
from .thumbnailer import (
    ThumbnailResult,
    compute_dhash,
    generate_thumbnails,
    thumbnail_relative_paths,
)

__all__ = [
    "ExtractedMetadata",
    "GeoLocation",
    "ResolvedDate",
    "ThumbnailResult",
    "compute_dhash",
    "detect_optional_media_tools",
    "extract_metadata",
    "format_geo_text",
    "generate_thumbnails",
    "resolve_capture_date",
    "reverse_geocode_coords",
    "thumbnail_relative_paths",
]
