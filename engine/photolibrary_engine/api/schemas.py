"""Pydantic v2 request and response schemas for the local loopback API."""

from __future__ import annotations

from typing import Any, Literal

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
    geo_country: str | None = None
    geo_state: str | None = None
    geo_city: str | None = None
    thumbhash: str | None
    has_thumb_sm: bool
    has_thumb_md: bool
    is_favorite: bool
    is_hidden: bool = False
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


class FacetCountResponse(BaseModel):
    value: str
    label: str
    count: int


class LibraryFacetsResponse(BaseModel):
    states: list[FacetCountResponse]
    countries: list[FacetCountResponse]
    cameras: list[FacetCountResponse]
    favorites_count: int
    hidden_count: int
    open_duplicates_count: int


class MediaDetailResponse(MediaItemResponse):
    captured_tz_offset: str | None
    orientation: int
    gps_lat: float | None
    gps_lon: float | None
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
    album_ids: list[str] = Field(default_factory=list)


class MediaPatchRequest(BaseModel):
    is_favorite: bool | None = None
    is_hidden: bool | None = None
    user_caption: str | None = None
    captured_at_utc: str | None = None
    geo_country: str | None = None
    geo_state: str | None = None
    geo_city: str | None = None
    geo_locality: str | None = None


class MediaBatchRequest(BaseModel):
    media_ids: list[str] = Field(min_length=1)
    is_favorite: bool | None = None
    is_hidden: bool | None = None


class MediaBatchResponse(BaseModel):
    updated_count: int


class DeleteOriginalRequest(BaseModel):
    confirm: bool = Field(description="Must be explicitly true to move an original file to trash.")


class DeleteOriginalResponse(BaseModel):
    media_id: str
    mode: Literal["recycle_bin", "quarantine"]
    original_path: str
    quarantine_path: str | None = None


# --- Virtual Albums ---


class AlbumCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    description: str | None = None
    album_type: Literal["manual", "smart"] = "manual"
    smart_filter: dict[str, Any] | None = None


class AlbumPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=140)
    description: str | None = None
    cover_media_id: str | None = None
    smart_filter: dict[str, Any] | None = None


class AlbumResponse(BaseModel):
    id: str
    title: str
    description: str | None
    album_type: Literal["manual", "smart"]
    smart_filter: dict[str, Any] | None
    cover_media_id: str | None
    item_count: int
    created_at: str
    updated_at: str


class AlbumItemsRequest(BaseModel):
    media_ids: list[str] = Field(min_length=1)


class AlbumItemsMutationResponse(BaseModel):
    affected_count: int


# --- Duplicate Review ---


class DuplicateScanRequest(BaseModel):
    max_hamming: int = Field(default=8, ge=0, le=20)


class DuplicateScanResponse(BaseModel):
    exact_groups: int
    near_groups: int
    total_open_groups: int
    dismissed_preserved: int
    phashes_backfilled: int


class DuplicateMemberResponse(BaseModel):
    media: MediaItemResponse
    similarity_score: float
    is_recommended_keep: bool
    blur_score: float | None


class DuplicateGroupResponse(BaseModel):
    id: str
    match_type: Literal["exact", "near"]
    status: Literal["open", "dismissed", "resolved"]
    created_at: str
    updated_at: str
    items: list[DuplicateMemberResponse]


# --- Optional Non-Destructive Copy-In Importer ---


class ImportPreviewRequest(BaseModel):
    import_dir: str = Field(min_length=1)


class ImportPreviewResponse(BaseModel):
    import_dir: str
    total_found: int
    new_count: int
    duplicate_skipped_count: int
    total_new_bytes: int
    sample_new_files: list[str]


class ImportExecuteRequest(BaseModel):
    import_dir: str = Field(min_length=1)
    target_source_id: str = Field(min_length=1)
    auto_sync: bool = True


class ImportExecuteResponse(BaseModel):
    target_source_id: str
    target_source_name: str
    copied_count: int
    skipped_duplicates: int
    failed_count: int
    errors: list[str]


class ShutdownResponse(BaseModel):
    status: Literal["shutting_down"] = "shutting_down"


class FolderPickResponse(BaseModel):
    path: str | None = None
    cancelled: bool = False
