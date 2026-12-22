"""Multi-source file discovery, Windows Volume GUID resolution, and move reconciliation."""

from .formats import (
    IGNORED_DIR_NAMES,
    PHOTO_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    VIDEO_EXTENSIONS,
    classify_media_type,
)
from .hashing import compute_fast_hash, compute_sha256
from .volumes import (
    VolumeInfo,
    find_mount_for_volume_guid,
    get_volume_info,
    resolve_source_location,
)

__all__ = [
    "IGNORED_DIR_NAMES",
    "PHOTO_EXTENSIONS",
    "SUPPORTED_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "VolumeInfo",
    "classify_media_type",
    "compute_fast_hash",
    "compute_sha256",
    "find_mount_for_volume_guid",
    "get_volume_info",
    "resolve_source_location",
]
