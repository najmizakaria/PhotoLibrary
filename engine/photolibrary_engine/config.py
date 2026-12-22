"""Configuration and persistent settings management for the local engine."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ResourceProfile = Literal["quiet", "balanced", "turbo"]


def default_app_data_root() -> Path:
    """Return a fast local SSD directory for DB, cache, and AI artifacts."""
    env_override = os.environ.get("PHOTOLIBRARY_APP_DATA_DIR")
    if env_override:
        return Path(env_override).expanduser().resolve()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return (Path(local_app_data) / "PhotoLibrary").resolve()

    return (Path.home() / ".photolibrary").resolve()


def default_originals_root() -> Path:
    """Return the default managed originals directory (never modified by scans)."""
    env_override = os.environ.get("PHOTOLIBRARY_ORIGINALS_DIR")
    if env_override:
        return Path(env_override).expanduser().resolve()
    return Path("D:/PhotoLibrary/Library/Originals")


def recommended_threads_for_profile(profile: ResourceProfile) -> int:
    """Compute a safe worker thread cap based on CPU cores and chosen profile."""
    cpu_count = os.cpu_count() or 4
    if profile == "quiet":
        return max(1, min(2, cpu_count // 4 or 1))
    if profile == "turbo":
        return max(2, cpu_count - 1)
    return max(2, cpu_count // 2)


class UserSettings(BaseModel):
    """User-configurable settings persisted to `<app_data_root>/settings.json`."""

    default_originals_root: str = Field(
        default_factory=lambda: str(default_originals_root()),
        description="Default folder containing source-separated original media subfolders.",
    )
    resource_profile: ResourceProfile = Field(
        default="balanced",
        description="Background compute intensity profile: quiet, balanced, or turbo.",
    )
    max_worker_threads: int = Field(
        default_factory=lambda: recommended_threads_for_profile("balanced"),
        ge=1,
        le=64,
        description="Maximum background worker threads for indexing and local AI.",
    )
    pause_on_battery: bool = Field(
        default=True,
        description="Automatically pause background AI jobs when running on battery power.",
    )
    biometrics_enabled: bool = Field(
        default=True,
        description="Enable local face detection and clustering.",
    )
    safe_delete_mode: Literal["recycle_bin", "quarantine"] = Field(
        default="recycle_bin",
        description="Where explicitly deleted originals are sent (never immediate unlink).",
    )


class EngineRuntimeConfig(BaseModel):
    """Runtime configuration for a single local sidecar session."""

    host: str = "127.0.0.1"
    port: int = 0
    app_data_root: Path = Field(default_factory=default_app_data_root)
    web_dist_dir: Path | None = None
    dev_cors_origins: list[str] = Field(default_factory=list)
    session_token: str = Field(
        default_factory=lambda: (
            os.environ.get("PHOTOLIBRARY_SESSION_TOKEN") or secrets.token_urlsafe(32)
        )
    )
    bootstrap_code: str = Field(
        default_factory=lambda: secrets.token_urlsafe(24)
    )
    heartbeat_interval_seconds: float = Field(default=5.0, gt=0.1)

    @property
    def database_dir(self) -> Path:
        return self.app_data_root / "Database"

    @property
    def database_path(self) -> Path:
        return self.database_dir / "photolibrary.db"

    @property
    def backups_dir(self) -> Path:
        return self.database_dir / "Backups"

    @property
    def cache_dir(self) -> Path:
        return self.app_data_root / "Cache"

    @property
    def thumbnails_dir(self) -> Path:
        return self.cache_dir / "Thumbnails"

    @property
    def video_previews_dir(self) -> Path:
        return self.cache_dir / "VideoPreviews"

    @property
    def face_crops_dir(self) -> Path:
        return self.cache_dir / "FaceCrops"

    @property
    def ai_data_dir(self) -> Path:
        return self.app_data_root / "AI_Data"

    @property
    def models_dir(self) -> Path:
        return self.ai_data_dir / "Models"

    @property
    def vectors_dir(self) -> Path:
        return self.ai_data_dir / "Vectors"

    @property
    def biometrics_dir(self) -> Path:
        return self.ai_data_dir / "Biometrics"

    @property
    def geo_data_dir(self) -> Path:
        return self.app_data_root / "GeoData"

    @property
    def quarantine_dir(self) -> Path:
        return self.app_data_root / "Quarantine"

    @property
    def logs_dir(self) -> Path:
        return self.app_data_root / "Logs"

    @property
    def settings_path(self) -> Path:
        return self.app_data_root / "settings.json"

    def ensure_app_data_directories(self) -> None:
        """Create app-owned runtime directories (never touches user Originals folders)."""
        for directory in (
            self.app_data_root,
            self.database_dir,
            self.backups_dir,
            self.thumbnails_dir,
            self.video_previews_dir,
            self.face_crops_dir,
            self.models_dir,
            self.vectors_dir,
            self.biometrics_dir,
            self.geo_data_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


class SettingsStore:
    """Atomically reads and persists `UserSettings` JSON in `<app_data_root>`."""

    def __init__(self, settings_path: Path) -> None:
        self._settings_path = settings_path

    def load(self) -> UserSettings:
        if not self._settings_path.exists():
            settings = UserSettings()
            self.save(settings)
            return settings

        raw = self._settings_path.read_text(encoding="utf-8")
        return UserSettings.model_validate_json(raw)

    def save(self, settings: UserSettings) -> UserSettings:
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._settings_path.with_suffix(".json.tmp")
        payload = json.dumps(settings.model_dump(mode="json"), indent=2)
        temp_path.write_text(payload + "\n", encoding="utf-8")
        temp_path.replace(self._settings_path)
        return settings
