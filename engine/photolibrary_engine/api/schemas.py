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
    stage: str = "idle"
    sources_total: int = 0
    sources_completed: int = 0
    sources_offline: int = 0
    current_source: str | None = None
    files_discovered: int = 0
    files_processed: int = 0
    stage_total: int = 0
    stage_processed: int = 0
    unchanged: int = 0
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    thumbnails_generated: int = 0
    errors_count: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    items_per_second: float | None = None
    estimated_finish_at: str | None = None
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
    has_video_sprite: bool = False
    video_sprite_frames: int | None = None
    is_favorite: bool
    is_hidden: bool = False
    availability: Literal["available", "offline", "missing", "trashed"]
    live_photo_group_id: str | None
    motion_type: Literal["apple_live", "android_motion"] | None = None
    has_motion_video: bool = False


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


class FaceDetectionResponse(BaseModel):
    id: str
    media_id: str
    person_id: str | None = None
    person_name: str | None = None
    person_is_self: bool = False
    bbox_x: float
    bbox_y: float
    bbox_w: float
    bbox_h: float
    det_confidence: float
    quality_score: float | None = None
    assignment_source: str
    file_name: str | None = None
    captured_at_utc: str | None = None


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
    faces: list[FaceDetectionResponse] = Field(default_factory=list)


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


# --- Milestone 3: Local AI Indexing & Hybrid Search ---


class AiJobStatsResponse(BaseModel):
    stage: str = "idle"
    provider_used: str = "unloaded"
    total_pending: int = 0
    processed: int = 0
    embedded: int = 0
    ocr_processed: int = 0
    ocr_text_found: int = 0
    faces_photos_processed: int = 0
    faces_detected: int = 0
    videos_processed: int = 0
    video_sprites_generated: int = 0
    video_keyframes_indexed: int = 0
    errors_count: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    items_per_second: float | None = None
    estimated_finish_at: str | None = None
    recent_errors: list[str] = Field(default_factory=list)


class AiJobStatusResponse(BaseModel):
    state: Literal[
        "idle",
        "downloading",
        "running",
        "paused",
        "paused_battery",
        "cancelling",
        "completed",
        "failed",
    ]
    mode: Literal["embeddings", "ocr", "faces", "videos", "all"] | None = None
    started_at: str | None = None
    finished_at: str | None = None
    last_error: str | None = None
    stats: AiJobStatsResponse


class AiOverviewResponse(BaseModel):
    accelerator_label: str
    gpu_accelerated: bool
    available_providers: list[str]
    model_version: str
    model_downloaded: bool
    face_model_version: str
    face_model_downloaded: bool
    biometrics_enabled: bool
    biometrics_encryption: str
    on_battery: bool
    total_photos: int
    embedded_photos: int
    ocr_photos: int
    faces_photos: int
    faces_detected: int
    people_count: int
    total_videos: int = 0
    indexed_videos: int = 0
    video_sprites_count: int = 0
    video_keyframes_count: int = 0
    indexed_vectors: int
    job: AiJobStatusResponse


class AiIndexStartRequest(BaseModel):
    mode: Literal["embeddings", "ocr", "faces", "videos", "all"] = "embeddings"


class ParsedChipResponse(BaseModel):
    kind: str
    label: str
    value: str


class HybridSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=60, ge=1, le=200)
    disabled_kinds: list[str] = Field(default_factory=list)


class HybridSearchHitResponse(BaseModel):
    media: MediaItemResponse
    score: float
    vector_similarity: float | None = None
    fts_matched: bool = False
    match_reasons: list[str] = Field(default_factory=list)
    matched_timestamp_ms: int | None = None


class HybridSearchResponse(BaseModel):
    raw_query: str
    visual_query: str
    chips: list[ParsedChipResponse]
    hits: list[HybridSearchHitResponse]
    total: int
    used_vector_search: bool
    used_fts_search: bool
    model_ready: bool
    indexed_vectors: int
    latency_ms: float


# --- Milestone 4: People & Biometrics ---


class PersonResponse(BaseModel):
    id: str
    display_name: str | None = None
    is_self: bool = False
    is_hidden: bool = False
    cover_face_id: str | None = None
    face_count: int = 0
    photo_count: int = 0
    created_at: str
    updated_at: str


class PersonPatchRequest(BaseModel):
    display_name: str | None = None
    is_self: bool | None = None
    is_hidden: bool | None = None
    cover_face_id: str | None = None


class PeopleMergeRequest(BaseModel):
    target_person_id: str = Field(min_length=1)
    source_person_ids: list[str] = Field(min_length=1)


class DetachFacesRequest(BaseModel):
    face_ids: list[str] = Field(min_length=1)
    target_person_id: str | None = None


class IgnoreFacesRequest(BaseModel):
    face_ids: list[str] = Field(min_length=1)


class IgnoreFacesResponse(BaseModel):
    ignored_count: int


class ReclusterRequest(BaseModel):
    rebuild_auto: bool = False
    sim_threshold: float = Field(default=0.58, ge=0.40, le=0.85)


class ReclusterResponse(BaseModel):
    faces_considered: int
    assigned_to_existing: int
    new_people_created: int
    total_people: int


class PurgeBiometricsRequest(BaseModel):
    confirm: bool = Field(description="Must be explicitly true to wipe all biometric data.")


class PurgeBiometricsResponse(BaseModel):
    faces_deleted: int
    people_deleted: int
    crops_deleted: int


class ClearPersonNamesRequest(BaseModel):
    confirm: bool = Field(
        description="Must be explicitly true to clear all saved person names and 'Me' markers."
    )


class ClearPersonNamesResponse(BaseModel):
    names_cleared: int
    empty_removed: int


# --- Milestone 5: Memories & Auto-Collections ---


MemoryTypeLiteral = Literal["on_this_day", "yearly", "trip", "event", "person"]


class MemoryResponse(BaseModel):
    id: str
    memory_type: MemoryTypeLiteral
    title: str
    subtitle: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    cover_media_id: str | None = None
    is_user_edited: bool = False
    is_dismissed: bool = False
    item_count: int = 0
    created_at: str
    updated_at: str


class MemoryDetailResponse(BaseModel):
    memory: MemoryResponse
    items: list[MediaItemResponse]


class MemoryPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    subtitle: str | None = Field(default=None, max_length=240)
    start_date: str | None = None
    end_date: str | None = None
    cover_media_id: str | None = None
    is_dismissed: bool | None = None


class MemoryGenerateResponse(BaseModel):
    created: int
    updated: int
    skipped_dismissed: int
    total_active: int


# --- Milestone 6: Backups, Portable Export & Maintenance Center ---


class BackupSnapshotResponse(BaseModel):
    filename: str
    path: str
    size_bytes: int
    sha256: str | None = None
    created_at: str
    reason: str
    media_count: int | None = None
    albums_count: int | None = None
    people_count: int | None = None


class BackupCreateRequest(BaseModel):
    reason: str = Field(default="manual", max_length=24)


class BackupRestoreRequest(BaseModel):
    filename: str = Field(min_length=1)
    confirm: bool = Field(description="Must be explicitly true to restore a backup snapshot.")


class BackupRestoreResponse(BaseModel):
    restored_from: str
    safety_backup: str
    schema_version: int
    media_count: int
    albums_count: int
    people_count: int


class CurationImportResponse(BaseModel):
    media_updated: int
    albums_imported: int
    album_links_added: int
    memories_updated: int


class ModelArtifactStatusResponse(BaseModel):
    name: str
    relpath: str
    present: bool
    size_bytes: int
    sha256_prefix: str | None = None


class StorageBreakdownResponse(BaseModel):
    database_bytes: int
    backups_bytes: int
    thumbnails_bytes: int
    video_previews_bytes: int
    face_crops_bytes: int
    vectors_bytes: int
    models_bytes: int
    quarantine_bytes: int
    logs_bytes: int


class HealthReportResponse(BaseModel):
    checked_at: str
    integrity_ok: bool
    integrity_messages: list[str]
    foreign_key_violations: int
    missing_catalog_count: int
    trashed_catalog_count: int
    pending_thumbnails_count: int
    orphan_cache_files: int
    orphan_cache_bytes: int
    storage: StorageBreakdownResponse
    models: list[ModelArtifactStatusResponse]


class CacheCleanupResponse(BaseModel):
    removed_files: int
    quarantine_removed: int
    reclaimed_bytes: int


class PurgeMissingResponse(BaseModel):
    purged_items: int


class ResetVectorsRequest(BaseModel):
    confirm: bool = False


class ResetVectorsResponse(BaseModel):
    cleared_photo_vectors: int
    cleared_video_keyframes: int


class OptimizeDbResponse(BaseModel):
    before_bytes: int
    after_bytes: int
    saved_bytes: int
