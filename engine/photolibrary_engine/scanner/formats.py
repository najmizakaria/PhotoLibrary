"""Supported photo and video extensions and directory ignore rules."""

from __future__ import annotations

from typing import Literal

STANDARD_PHOTO_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
)
HEIF_EXTENSIONS: frozenset[str] = frozenset({".heic", ".heif", ".avif"})
RAW_EXTENSIONS: frozenset[str] = frozenset(
    {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}
)
PHOTO_EXTENSIONS: frozenset[str] = STANDARD_PHOTO_EXTENSIONS | HEIF_EXTENSIONS | RAW_EXTENSIONS

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".mkv", ".avi", ".3gp", ".m4v", ".webm", ".mts", ".m2ts"}
)
SUPPORTED_EXTENSIONS: frozenset[str] = PHOTO_EXTENSIONS | VIDEO_EXTENSIONS

IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {
        "$recycle.bin",
        "system volume information",
        ".git",
        "__pycache__",
        "@eadir",
        ".trashes",
        ".spotlight-v100",
        ".fseventsd",
        "thumbs",
    }
)


def classify_media_type(extension: str) -> Literal["photo", "video"] | None:
    """Return `'photo'`, `'video'`, or `None` for unsupported extensions."""
    ext = extension.lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext in PHOTO_EXTENSIONS:
        return "photo"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None
