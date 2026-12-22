"""Cross-platform discovery for optional media CLI helpers (ffmpeg, ffprobe, exiftool)."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def find_tool(name: str) -> str | None:
    """Locate an executable on PATH or common Windows WinGet link directories."""
    direct = shutil.which(name)
    if direct:
        return direct

    if sys.platform == "win32":
        exe_name = name if name.lower().endswith(".exe") else f"{name}.exe"
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            winget_link = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / exe_name
            if winget_link.is_file():
                return str(winget_link)

    return None
