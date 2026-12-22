export type ResourceProfile = "quiet" | "balanced" | "turbo";
export type SafeDeleteMode = "recycle_bin" | "quarantine";
export type SourceType = "managed" | "external";
export type SourceStatus = "online" | "offline" | "scanning";

export interface CatalogSummary {
  schema_version: number;
  journal_mode: string;
  sources_count: number;
  media_count: number;
  albums_count: number;
  people_count: number;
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
  last_scan_started_at: string | null;
  last_scan_completed_at: string | null;
  created_at: string;
  updated_at: string;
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
