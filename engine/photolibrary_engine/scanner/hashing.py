"""Read-only fast partial hashing and full SHA-256 verification."""

from __future__ import annotations

import hashlib
from pathlib import Path

_SAMPLE_CHUNK_BYTES = 64 * 1024  # 64 KiB (first + middle + last)
_STREAM_BUFFER_BYTES = 1024 * 1024  # 1 MiB


def compute_fast_hash(file_path: Path, size_bytes: int | None = None) -> str:
    """Compute a fast C-accelerated BLAKE2b partial fingerprint strictly read-only.

    Combines file size with first, middle, and last 64 KiB slices (or full contents
    for files <= 192 KiB) so large videos hash in milliseconds even on HDDs.
    """
    actual_size = size_bytes if size_bytes is not None else file_path.stat().st_size
    hasher = hashlib.blake2b(digest_size=16)
    hasher.update(actual_size.to_bytes(8, byteorder="little", signed=False))

    with file_path.open("rb") as fh:
        if actual_size <= _SAMPLE_CHUNK_BYTES * 3:
            hasher.update(fh.read())
        else:
            hasher.update(fh.read(_SAMPLE_CHUNK_BYTES))
            mid_offset = max(0, (actual_size // 2) - (_SAMPLE_CHUNK_BYTES // 2))
            fh.seek(mid_offset)
            hasher.update(fh.read(_SAMPLE_CHUNK_BYTES))
            fh.seek(max(0, actual_size - _SAMPLE_CHUNK_BYTES))
            hasher.update(fh.read(_SAMPLE_CHUNK_BYTES))

    return hasher.hexdigest()


def compute_sha256(file_path: Path) -> str:
    """Compute full byte-for-byte SHA-256 hash strictly read-only."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(_STREAM_BUFFER_BYTES):
            hasher.update(chunk)
    return hasher.hexdigest()
