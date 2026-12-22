"""Pydantic v2 request and response schemas for the local loopback API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..config import ResourceProfile, UserSettings


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    pid: int
    uptime_seconds: float
    schema_version: int
    journal_mode: str


class CatalogSummaryResponse(BaseModel):
    schema_version: int
    journal_mode: str
    sources_count: int
    media_count: int
    albums_count: int
    people_count: int


class SyncErrorResponse(BaseModel):
    source_name: str
    relative_path: str
    error: str
    ts: str


class SyncStatsResponse(BaseModel):
    sources_total: int = 0
    sources_completed: int = 0
    sources_offline: int = 0
    current_source: str | None = None
    files_discovered: int = 0
    files_processed: int = 0
    unchanged: int = 0
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    thumbnails_generated: int = 0
    errors_count: int = 0
    recent_errors: list[SyncErrorResponse] = Field(default_factory=list)


class SyncStatusResponse(BaseModel):
    state: Literal["idle", "running", "paused", "cancelling", "completed", "failed"]
    source_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    last_error: str | None = None
    stats: SyncStatsResponse


class SyncStartRequest(BaseModel):
    source_id: str | None = None


class EngineStatusResponse(BaseModel):
    version: str
    pid: int
    uptime_seconds: float
    app_data_root: str
    database_path: str
    thumbnails_dir: str
    websocket_clients: int
    tools: dict[str, bool] = Field(default_factory=dict)
    sync: SyncStatusResponse
    catalog: CatalogSummaryResponse
    settings: UserSettings


class SettingsPatchRequest(BaseModel):
    default_originals_root: str | None = None
    resource_profile: ResourceProfile | None = None
    max_worker_threads: int | None = Field(default=None, ge=1, le=64)
    pause_on_battery: bool | None = None
    biometrics_enabled: bool | None = None
    safe_delete_mode: Literal["recycle_bin", "quarantine"] | None = None


class SourceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_type: Literal["managed", "external"] = "managed"
    root_path: str = Field(min_length=1)
    volume_guid: str | None = None
    volume_label: str | None = None


class SourceResponse(BaseModel):
    id: str
    name: str
    source_type: Literal["managed", "external"]
    volume_guid: str | None
    volume_label: str | None
    root_path: str
    status: Literal["online", "offline", "scanning"]
    media_count: int = 0
    last_scan_started_at: str | None
    last_scan_completed_at: str | None
    created_at: str
    updated_at: str


class MediaItemResponse(BaseModel):
    id: str
    source_id: str
    source_name: str
    source_status: Literal["online", "offline", "scanning"]
    relative_path: str
    file_name: str
    extension: str
    media_type: Literal["photo", "video"]
    size_bytes: int
    width: int | None
    height: int | None
    duration_ms: int | None
    captured_at_utc: str | None
    date_source: str
    thumbhash: str | None
    has_thumb_sm: bool
    has_thumb_md: bool
    is_favorite: bool
    availability: Literal["available", "offline", "missing", "trashed"]
    live_photo_group_id: str | None


class MediaListResponse(BaseModel):
    items: list[MediaItemResponse]
    total: int
    limit: int
    offset: int
    has_more: bool


class TimelineBucketResponse(BaseModel):
    year_month: str
    count: int


class MediaDetailResponse(MediaItemResponse):
    captured_tz_offset: str | None
    orientation: int
    gps_lat: float | None
    gps_lon: float | None
    geo_country: str | None
    geo_state: str | None
    geo_city: str | None
    geo_locality: str | None
    user_caption: str | None
    blur_score: float | None
    camera_make: str | None
    camera_model: str | None
    lens_model: str | None
    iso: int | None
    aperture: float | None
    shutter_speed: str | None
    focal_length: float | None
    video_codec: str | None
    audio_codec: str | None
    fps: float | None
    thumb_state: str
    last_error: str | None


class ShutdownResponse(BaseModel):
    status: Literal["shutting_down"] = "shutting_down"


class FolderPickResponse(BaseModel):
    path: str | None = None
    cancelled: bool = False
