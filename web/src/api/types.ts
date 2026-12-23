export type ResourceProfile = "quiet" | "balanced" | "turbo";
export type SafeDeleteMode = "recycle_bin" | "quarantine";
export type SourceType = "managed" | "external";
export type SourceStatus = "online" | "offline" | "scanning";
export type MediaType = "photo" | "video";
export type MediaAvailability = "available" | "offline" | "missing" | "trashed";
export type AlbumType = "manual" | "smart";
export type DuplicateMatchType = "exact" | "near";
export type SyncRunState =
  | "idle"
  | "running"
  | "paused"
  | "cancelling"
  | "completed"
  | "failed";

export interface CatalogSummary {
  schema_version: number;
  journal_mode: string;
  sources_count: number;
  media_count: number;
  albums_count: number;
  people_count: number;
}

export interface SyncErrorItem {
  source_name: string;
  relative_path: string;
  error: string;
  ts: string;
}

export interface SyncStats {
  stage?: string;
  sources_total: number;
  sources_completed: number;
  sources_offline: number;
  current_source: string | null;
  files_discovered: number;
  files_processed: number;
  stage_total?: number;
  stage_processed?: number;
  unchanged: number;
  added: number;
  updated: number;
  moved: number;
  missing: number;
  thumbnails_generated: number;
  errors_count: number;
  elapsed_seconds?: number;
  eta_seconds?: number | null;
  items_per_second?: number | null;
  estimated_finish_at?: string | null;
  recent_errors: SyncErrorItem[];
}

export interface SyncStatus {
  state: SyncRunState;
  source_id: string | null;
  started_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  stats: SyncStats;
}

export interface UserSettings {
  default_originals_root: string;
  resource_profile: ResourceProfile;
  max_worker_threads: number;
  pause_on_battery: boolean;
  biometrics_enabled: boolean;
  safe_delete_mode: SafeDeleteMode;
}

export interface EngineStatus {
  version: string;
  pid: number;
  uptime_seconds: number;
  app_data_root: string;
  database_path: string;
  thumbnails_dir: string;
  websocket_clients: number;
  tools: Record<string, boolean>;
  sync: SyncStatus;
  catalog: CatalogSummary;
  settings: UserSettings;
}

export interface MediaSource {
  id: string;
  name: string;
  source_type: SourceType;
  volume_guid: string | null;
  volume_label: string | null;
  root_path: string;
  status: SourceStatus;
  media_count: number;
  last_scan_started_at: string | null;
  last_scan_completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MediaItem {
  id: string;
  source_id: string;
  source_name: string;
  source_status: SourceStatus;
  relative_path: string;
  file_name: string;
  extension: string;
  media_type: MediaType;
  size_bytes: number;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  captured_at_utc: string | null;
  date_source: string;
  geo_country: string | null;
  geo_state: string | null;
  geo_city: string | null;
  thumbhash: string | null;
  has_thumb_sm: boolean;
  has_thumb_md: boolean;
  has_video_sprite?: boolean;
  video_sprite_frames?: number | null;
  is_favorite: boolean;
  is_hidden: boolean;
  availability: MediaAvailability;
  live_photo_group_id: string | null;
  motion_type?: "apple_live" | "android_motion" | null;
  has_motion_video?: boolean;
}

export interface MediaListResponse {
  items: MediaItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface TimelineBucket {
  year_month: string;
  count: number;
}

export interface FacetCount {
  value: string;
  label: string;
  count: number;
}

export interface LibraryFacets {
  states: FacetCount[];
  countries: FacetCount[];
  cameras: FacetCount[];
  favorites_count: number;
  hidden_count: number;
  open_duplicates_count: number;
}

export interface FaceDetection {
  id: string;
  media_id: string;
  person_id: string | null;
  person_name: string | null;
  person_is_self: boolean;
  bbox_x: number;
  bbox_y: number;
  bbox_w: number;
  bbox_h: number;
  det_confidence: number;
  quality_score: number | null;
  assignment_source: string;
  file_name: string | null;
  captured_at_utc: string | null;
}

export interface Person {
  id: string;
  display_name: string | null;
  is_self: boolean;
  is_hidden: boolean;
  cover_face_id: string | null;
  face_count: number;
  photo_count: number;
  created_at: string;
  updated_at: string;
}

export interface MediaDetail extends MediaItem {
  captured_tz_offset: string | null;
  orientation: number;
  gps_lat: number | null;
  gps_lon: number | null;
  geo_locality: string | null;
  user_caption: string | null;
  blur_score: number | null;
  camera_make: string | null;
  camera_model: string | null;
  lens_model: string | null;
  iso: number | null;
  aperture: number | null;
  shutter_speed: string | null;
  focal_length: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  fps: number | null;
  thumb_state: string;
  last_error: string | null;
  album_ids: string[];
  faces: FaceDetection[];
}

export interface MediaPatch {
  is_favorite?: boolean;
  is_hidden?: boolean;
  user_caption?: string | null;
  captured_at_utc?: string | null;
  geo_country?: string | null;
  geo_state?: string | null;
  geo_city?: string | null;
  geo_locality?: string | null;
}

export interface SmartAlbumFilter {
  favorites_only?: boolean;
  source_id?: string;
  media_type?: MediaType;
  geo_state?: string;
  geo_country?: string;
  year?: string;
  camera?: string;
}

export interface Album {
  id: string;
  title: string;
  description: string | null;
  album_type: AlbumType;
  smart_filter: SmartAlbumFilter | null;
  cover_media_id: string | null;
  item_count: number;
  created_at: string;
  updated_at: string;
}

export interface DuplicateMember {
  media: MediaItem;
  similarity_score: number;
  is_recommended_keep: boolean;
  blur_score: number | null;
}

export interface DuplicateGroup {
  id: string;
  match_type: DuplicateMatchType;
  status: "open" | "dismissed" | "resolved";
  created_at: string;
  updated_at: string;
  items: DuplicateMember[];
}

export interface DuplicateScanResult {
  exact_groups: number;
  near_groups: number;
  total_open_groups: number;
  dismissed_preserved: number;
  phashes_backfilled: number;
}

export interface ImportPreview {
  import_dir: string;
  total_found: number;
  new_count: number;
  duplicate_skipped_count: number;
  total_new_bytes: number;
  sample_new_files: string[];
}

export interface ImportExecuteResult {
  target_source_id: string;
  target_source_name: string;
  copied_count: number;
  skipped_duplicates: number;
  failed_count: number;
  errors: string[];
}

export interface EngineEvent {
  type: string;
  ts?: string;
  payload: Record<string, unknown>;
}

export interface FolderPickResult {
  path: string | null;
  cancelled: boolean;
}

export type AiJobMode = "embeddings" | "ocr" | "faces" | "videos" | "all";
export type AiJobState =
  | "idle"
  | "downloading"
  | "running"
  | "paused"
  | "paused_battery"
  | "cancelling"
  | "completed"
  | "failed";

export interface AiJobStats {
  stage: string;
  provider_used: string;
  total_pending: number;
  processed: number;
  embedded: number;
  ocr_processed: number;
  ocr_text_found: number;
  faces_photos_processed: number;
  faces_detected: number;
  videos_processed: number;
  video_sprites_generated: number;
  video_keyframes_indexed: number;
  errors_count: number;
  elapsed_seconds?: number;
  eta_seconds?: number | null;
  items_per_second?: number | null;
  estimated_finish_at?: string | null;
  recent_errors: string[];
}

export interface AiJobStatus {
  state: AiJobState;
  mode: AiJobMode | null;
  started_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  stats: AiJobStats;
}

export interface AiOverview {
  accelerator_label: string;
  gpu_accelerated: boolean;
  available_providers: string[];
  model_version: string;
  model_downloaded: boolean;
  face_model_version: string;
  face_model_downloaded: boolean;
  biometrics_enabled: boolean;
  biometrics_encryption: string;
  on_battery: boolean;
  total_photos: number;
  embedded_photos: number;
  ocr_photos: number;
  faces_photos: number;
  faces_detected: number;
  people_count: number;
  total_videos: number;
  indexed_videos: number;
  video_sprites_count: number;
  video_keyframes_count: number;
  indexed_vectors: number;
  job: AiJobStatus;
}

export interface ParsedChip {
  kind: string;
  label: string;
  value: string;
}

export interface HybridSearchHit {
  media: MediaItem;
  score: number;
  vector_similarity: number | null;
  fts_matched: boolean;
  match_reasons: string[];
  matched_timestamp_ms: number | null;
}

export interface HybridSearchResponse {
  raw_query: string;
  visual_query: string;
  chips: ParsedChip[];
  hits: HybridSearchHit[];
  total: number;
  used_vector_search: boolean;
  used_fts_search: boolean;
  model_ready: boolean;
  indexed_vectors: number;
  latency_ms: number;
}

export type MemoryType = "on_this_day" | "yearly" | "trip" | "event" | "person";

export interface MemoryItem {
  id: string;
  memory_type: MemoryType;
  title: string;
  subtitle: string | null;
  start_date: string | null;
  end_date: string | null;
  cover_media_id: string | null;
  is_user_edited: boolean;
  is_dismissed: boolean;
  item_count: number;
  created_at: string;
  updated_at: string;
}

export interface MemoryDetail {
  memory: MemoryItem;
  items: MediaItem[];
}

export interface MemoryGenerateResult {
  created: number;
  updated: number;
  skipped_dismissed: number;
  total_active: number;
}

export interface BackupSnapshot {
  filename: string;
  path: string;
  size_bytes: number;
  sha256: string | null;
  created_at: string;
  reason: string;
  media_count: number | null;
  albums_count: number | null;
  people_count: number | null;
}

export interface BackupRestoreResult {
  restored_from: string;
  safety_backup: string;
  schema_version: number;
  media_count: number;
  albums_count: number;
  people_count: number;
}

export interface CurationImportResult {
  media_updated: number;
  albums_imported: number;
  album_links_added: number;
  memories_updated: number;
}

export interface ModelArtifactStatus {
  name: string;
  relpath: string;
  present: boolean;
  size_bytes: number;
  sha256_prefix: string | null;
}

export interface StorageBreakdown {
  database_bytes: number;
  backups_bytes: number;
  thumbnails_bytes: number;
  video_previews_bytes: number;
  face_crops_bytes: number;
  vectors_bytes: number;
  models_bytes: number;
  quarantine_bytes: number;
  logs_bytes: number;
}

export interface MaintenanceHealthReport {
  checked_at: string;
  integrity_ok: boolean;
  integrity_messages: string[];
  foreign_key_violations: number;
  missing_catalog_count: number;
  trashed_catalog_count: number;
  pending_thumbnails_count: number;
  orphan_cache_files: number;
  orphan_cache_bytes: number;
  storage: StorageBreakdown;
  models: ModelArtifactStatus[];
}

export interface CacheCleanupResult {
  removed_files: number;
  quarantine_removed: number;
  reclaimed_bytes: number;
}

export interface OptimizeDbResult {
  before_bytes: number;
  after_bytes: number;
  saved_bytes: number;
}
