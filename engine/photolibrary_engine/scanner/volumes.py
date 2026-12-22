"""Windows Volume GUID detection and drive-letter remapping for external drives."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class VolumeInfo:
    volume_guid: str | None
    volume_label: str | None
    mount_point: str | None


def _get_windows_volume_info(target_path: Path) -> VolumeInfo:
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf_len = 261
    mount_buf = ctypes.create_unicode_buffer(buf_len)

    if not kernel32.GetVolumePathNameW(str(target_path), mount_buf, buf_len):
        return VolumeInfo(None, None, None)

    mount_point = mount_buf.value
    guid_buf = ctypes.create_unicode_buffer(buf_len)
    volume_guid: str | None = None
    if kernel32.GetVolumeNameForVolumeMountPointW(mount_point, guid_buf, buf_len):
        volume_guid = guid_buf.value

    label_buf = ctypes.create_unicode_buffer(buf_len)
    fs_buf = ctypes.create_unicode_buffer(buf_len)
    volume_label: str | None = None
    if kernel32.GetVolumeInformationW(
        mount_point,
        label_buf,
        buf_len,
        None,
        None,
        None,
        fs_buf,
        buf_len,
    ):
        volume_label = label_buf.value or None

    return VolumeInfo(
        volume_guid=volume_guid,
        volume_label=volume_label,
        mount_point=mount_point,
    )


def get_volume_info(path: str | Path) -> VolumeInfo:
    """Inspect Windows Volume GUID, label, and mount point for an existing path."""
    target = Path(path)
    if sys.platform != "win32" or not target.exists():
        return VolumeInfo(None, None, None)
    try:
        return _get_windows_volume_info(target)
    except Exception:
        return VolumeInfo(None, None, None)


def find_mount_for_volume_guid(volume_guid: str) -> str | None:
    """Scan mounted Windows logical drives to locate a remapped Volume GUID."""
    if sys.platform != "win32" or not volume_guid:
        return None
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        bitmask = int(kernel32.GetLogicalDrives())
        guid_buf = ctypes.create_unicode_buffer(261)
        normalized = volume_guid.lower()
        for idx in range(26):
            if bitmask & (1 << idx):
                drive_root = f"{chr(65 + idx)}:\\"
                if kernel32.GetVolumeNameForVolumeMountPointW(drive_root, guid_buf, 261):
                    if guid_buf.value.lower() == normalized:
                        return drive_root
    except Exception:
        return None
    return None


def resolve_source_location(
    root_path: str,
    volume_guid: str | None = None,
) -> tuple[Path | None, str, str | None, str | None]:
    """Resolve a registered source folder, remapping Windows drive letters via Volume GUID.

    Returns `(resolved_path, status, current_volume_guid, current_volume_label)`.
    """
    direct = Path(root_path)
    if direct.exists() and direct.is_dir():
        info = get_volume_info(direct)
        return (
            direct,
            "online",
            info.volume_guid or volume_guid,
            info.volume_label,
        )

    if volume_guid and sys.platform == "win32":
        new_mount = find_mount_for_volume_guid(volume_guid)
        if new_mount:
            # Replace old drive anchor (e.g. E:\Drive3 -> F:\Drive3)
            drive_part = direct.drive
            if drive_part:
                tail = str(direct)[len(drive_part) :].lstrip("\\/")
                remapped = Path(new_mount) / tail
                if remapped.exists() and remapped.is_dir():
                    info = get_volume_info(remapped)
                    return (
                        remapped,
                        "online",
                        info.volume_guid or volume_guid,
                        info.volume_label,
                    )

    return None, "offline", volume_guid, None
