import type {
  AiJobMode,
  AiJobStatus,
  AiOverview,
  Album,
  AlbumType,
  BackupRestoreResult,
  BackupSnapshot,
  CacheCleanupResult,
  CurationImportResult,
  DuplicateGroup,
  DuplicateMatchType,
  DuplicateScanResult,
  EngineEvent,
  EngineStatus,
  FaceDetection,
  FolderPickResult,
  HybridSearchResponse,
  ImportExecuteResult,
  ImportPreview,
  LibraryFacets,
  MaintenanceHealthReport,
  MediaDetail,
  MediaListResponse,
  MediaPatch,
  MediaSource,
  MediaType,
  MemoryDetail,
  MemoryGenerateResult,
  MemoryItem,
  MemoryType,
  OptimizeDbResult,
  Person,
  SmartAlbumFilter,
  SourceType,
  SyncStatus,
  TimelineBucket,
  UserSettings,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers ?? {}),
    },
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  if (!response.ok) {
    let detail = text || response.statusText;
    try {
      const parsed = JSON.parse(text) as { detail?: string };
      if (typeof parsed.detail === "string") {
        detail = parsed.detail;
      }
    } catch {
      // Keep plain text fallback
    }
    throw new ApiError(response.status, detail);
  }

  return (text ? JSON.parse(text) : undefined) as T;
}

export function mediaThumbUrl(mediaId: string, size: "sm" | "md"): string {
  return `/api/v1/media/${encodeURIComponent(mediaId)}/thumb/${size}`;
}

export function mediaOriginalUrl(mediaId: string): string {
  return `/api/v1/media/${encodeURIComponent(mediaId)}/original`;
}

export function mediaSpriteUrl(mediaId: string): string {
  return `/api/v1/media/${encodeURIComponent(mediaId)}/sprite`;
}

export function mediaMotionUrl(mediaId: string): string {
  return `/api/v1/media/${encodeURIComponent(mediaId)}/motion`;
}

export function faceCropUrl(faceId: string): string {
  return `/api/v1/faces/${encodeURIComponent(faceId)}/crop`;
}

export const engineApi = {
  getStatus(): Promise<EngineStatus> {
    return requestJson<EngineStatus>("/api/v1/status");
  },

  updateSettings(patch: Partial<UserSettings>): Promise<UserSettings> {
    return requestJson<UserSettings>("/api/v1/settings", {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  listSources(): Promise<MediaSource[]> {
    return requestJson<MediaSource[]>("/api/v1/sources");
  },

  registerSource(input: {
    name: string;
    source_type: SourceType;
    root_path: string;
  }): Promise<MediaSource> {
    return requestJson<MediaSource>("/api/v1/sources", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  unregisterSource(sourceId: string, force = false): Promise<void> {
    const query = force ? "?force=true" : "";
    return requestJson<void>(`/api/v1/sources/${encodeURIComponent(sourceId)}${query}`, {
      method: "DELETE",
    });
  },

  startSync(sourceId?: string): Promise<SyncStatus> {
    return requestJson<SyncStatus>("/api/v1/sync", {
      method: "POST",
      body: JSON.stringify(sourceId ? { source_id: sourceId } : {}),
    });
  },

  pauseSync(): Promise<SyncStatus> {
    return requestJson<SyncStatus>("/api/v1/sync/pause", { method: "POST" });
  },

  resumeSync(): Promise<SyncStatus> {
    return requestJson<SyncStatus>("/api/v1/sync/resume", { method: "POST" });
  },

  cancelSync(): Promise<SyncStatus> {
    return requestJson<SyncStatus>("/api/v1/sync/cancel", { method: "POST" });
  },

  getSyncStatus(): Promise<SyncStatus> {
    return requestJson<SyncStatus>("/api/v1/sync/status");
  },

  listMedia(params: {
    limit?: number;
    offset?: number;
    source_id?: string | null;
    media_type?: MediaType | null;
    year_month?: string | null;
    search?: string | null;
    favorites_only?: boolean;
    show_hidden?: boolean;
    album_id?: string | null;
    person_id?: string | null;
    geo_state?: string | null;
    camera?: string | null;
  }): Promise<MediaListResponse> {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    if (params.source_id) query.set("source_id", params.source_id);
    if (params.media_type) query.set("media_type", params.media_type);
    if (params.year_month) query.set("year_month", params.year_month);
    if (params.search && params.search.trim()) query.set("search", params.search.trim());
    if (params.favorites_only) query.set("favorites_only", "true");
    if (params.show_hidden) query.set("show_hidden", "true");
    if (params.album_id) query.set("album_id", params.album_id);
    if (params.person_id) query.set("person_id", params.person_id);
    if (params.geo_state) query.set("geo_state", params.geo_state);
    if (params.camera) query.set("camera", params.camera);
    const qs = query.toString();
    return requestJson<MediaListResponse>(qs ? `/api/v1/media?${qs}` : "/api/v1/media");
  },

  listMediaBuckets(params: {
    source_id?: string | null;
    media_type?: MediaType | null;
    favorites_only?: boolean;
    geo_state?: string | null;
  }): Promise<TimelineBucket[]> {
    const query = new URLSearchParams();
    if (params.source_id) query.set("source_id", params.source_id);
    if (params.media_type) query.set("media_type", params.media_type);
    if (params.favorites_only) query.set("favorites_only", "true");
    if (params.geo_state) query.set("geo_state", params.geo_state);
    const qs = query.toString();
    return requestJson<TimelineBucket[]>(
      qs ? `/api/v1/media/buckets?${qs}` : "/api/v1/media/buckets",
    );
  },

  getFacets(): Promise<LibraryFacets> {
    return requestJson<LibraryFacets>("/api/v1/media/facets");
  },

  getMediaDetail(mediaId: string): Promise<MediaDetail> {
    return requestJson<MediaDetail>(`/api/v1/media/${encodeURIComponent(mediaId)}`);
  },

  updateMediaMetadata(mediaId: string, patch: MediaPatch): Promise<MediaDetail> {
    return requestJson<MediaDetail>(`/api/v1/media/${encodeURIComponent(mediaId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  batchUpdateMedia(input: {
    media_ids: string[];
    is_favorite?: boolean;
    is_hidden?: boolean;
  }): Promise<{ updated_count: number }> {
    return requestJson<{ updated_count: number }>("/api/v1/media/batch", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  deleteOriginal(mediaId: string): Promise<{
    media_id: string;
    mode: string;
    original_path: string;
    quarantine_path: string | null;
  }> {
    return requestJson(`/api/v1/media/${encodeURIComponent(mediaId)}/delete-original`, {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
  },

  // --- Albums ---

  listAlbums(): Promise<Album[]> {
    return requestJson<Album[]>("/api/v1/albums");
  },

  createAlbum(input: {
    title: string;
    description?: string | null;
    album_type: AlbumType;
    smart_filter?: SmartAlbumFilter | null;
  }): Promise<Album> {
    return requestJson<Album>("/api/v1/albums", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  deleteAlbum(albumId: string): Promise<void> {
    return requestJson<void>(`/api/v1/albums/${encodeURIComponent(albumId)}`, {
      method: "DELETE",
    });
  },

  addItemsToAlbum(albumId: string, mediaIds: string[]): Promise<{ affected_count: number }> {
    return requestJson<{ affected_count: number }>(
      `/api/v1/albums/${encodeURIComponent(albumId)}/items`,
      {
        method: "POST",
        body: JSON.stringify({ media_ids: mediaIds }),
      },
    );
  },

  removeItemsFromAlbum(albumId: string, mediaIds: string[]): Promise<{ affected_count: number }> {
    return requestJson<{ affected_count: number }>(
      `/api/v1/albums/${encodeURIComponent(albumId)}/items`,
      {
        method: "DELETE",
        body: JSON.stringify({ media_ids: mediaIds }),
      },
    );
  },

  // --- Duplicates ---

  scanDuplicates(maxHamming = 8): Promise<DuplicateScanResult> {
    return requestJson<DuplicateScanResult>("/api/v1/duplicates/scan", {
      method: "POST",
      body: JSON.stringify({ max_hamming: maxHamming }),
    });
  },

  listDuplicates(matchType?: DuplicateMatchType | null): Promise<DuplicateGroup[]> {
    const qs = matchType ? `?match_type=${encodeURIComponent(matchType)}` : "";
    return requestJson<DuplicateGroup[]>(`/api/v1/duplicates${qs}`);
  },

  dismissDuplicateGroup(groupId: string): Promise<void> {
    return requestJson<void>(`/api/v1/duplicates/${encodeURIComponent(groupId)}/dismiss`, {
      method: "POST",
    });
  },

  // --- Copy-In Importer ---

  previewImport(importDir: string): Promise<ImportPreview> {
    return requestJson<ImportPreview>("/api/v1/import/preview", {
      method: "POST",
      body: JSON.stringify({ import_dir: importDir }),
    });
  },

  executeImport(input: {
    import_dir: string;
    target_source_id: string;
    auto_sync?: boolean;
  }): Promise<ImportExecuteResult> {
    return requestJson<ImportExecuteResult>("/api/v1/import/execute", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  // --- Local AI & Hybrid Search ---

  getAiStatus(): Promise<AiOverview> {
    return requestJson<AiOverview>("/api/v1/ai/status");
  },

  startAiIndexing(mode: AiJobMode): Promise<AiJobStatus> {
    return requestJson<AiJobStatus>("/api/v1/ai/index", {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
  },

  pauseAiIndexing(): Promise<AiJobStatus> {
    return requestJson<AiJobStatus>("/api/v1/ai/pause", { method: "POST" });
  },

  resumeAiIndexing(): Promise<AiJobStatus> {
    return requestJson<AiJobStatus>("/api/v1/ai/resume", { method: "POST" });
  },

  cancelAiIndexing(): Promise<AiJobStatus> {
    return requestJson<AiJobStatus>("/api/v1/ai/cancel", { method: "POST" });
  },

  hybridSearch(input: {
    query: string;
    limit?: number;
    disabled_kinds?: string[];
  }): Promise<HybridSearchResponse> {
    return requestJson<HybridSearchResponse>("/api/v1/search/hybrid", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  // --- People & Biometric Governance (Milestone 4) ---

  listPeople(includeHidden = false): Promise<Person[]> {
    const qs = includeHidden ? "?include_hidden=true" : "";
    return requestJson<Person[]>(`/api/v1/people${qs}`);
  },

  updatePerson(
    personId: string,
    patch: {
      display_name?: string | null;
      is_self?: boolean;
      is_hidden?: boolean;
      cover_face_id?: string | null;
    },
  ): Promise<Person> {
    return requestJson<Person>(`/api/v1/people/${encodeURIComponent(personId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  listPersonFaces(personId: string): Promise<FaceDetection[]> {
    return requestJson<FaceDetection[]>(
      `/api/v1/people/${encodeURIComponent(personId)}/faces`,
    );
  },

  mergePeople(targetPersonId: string, sourcePersonIds: string[]): Promise<Person> {
    return requestJson<Person>("/api/v1/people/merge", {
      method: "POST",
      body: JSON.stringify({
        target_person_id: targetPersonId,
        source_person_ids: sourcePersonIds,
      }),
    });
  },

  detachFaces(
    personId: string,
    faceIds: string[],
    targetPersonId?: string | null,
  ): Promise<Person> {
    return requestJson<Person>(
      `/api/v1/people/${encodeURIComponent(personId)}/detach-faces`,
      {
        method: "POST",
        body: JSON.stringify({
          face_ids: faceIds,
          target_person_id: targetPersonId ?? null,
        }),
      },
    );
  },

  ignoreFaces(faceIds: string[]): Promise<{ ignored_count: number }> {
    return requestJson<{ ignored_count: number }>("/api/v1/faces/ignore", {
      method: "POST",
      body: JSON.stringify({ face_ids: faceIds }),
    });
  },

  reclusterPeople(
    rebuildAuto = false,
    simThreshold = 0.58,
  ): Promise<{
    faces_considered: number;
    assigned_to_existing: number;
    new_people_created: number;
    total_people: number;
  }> {
    return requestJson("/api/v1/people/recluster", {
      method: "POST",
      body: JSON.stringify({
        rebuild_auto: rebuildAuto,
        sim_threshold: simThreshold,
      }),
    });
  },

  purgeBiometrics(): Promise<{
    faces_deleted: number;
    people_deleted: number;
    crops_deleted: number;
  }> {
    return requestJson("/api/v1/people/purge-biometrics", {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
  },

  clearAllPersonNames(): Promise<{
    names_cleared: number;
    empty_removed: number;
  }> {
    return requestJson("/api/v1/people/clear-names", {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
  },

  deleteEmptyPerson(personId: string): Promise<void> {
    return requestJson<void>(`/api/v1/people/${encodeURIComponent(personId)}`, {
      method: "DELETE",
    });
  },

  // --- Memories & Auto-Collections (Milestone 5) ---

  listMemories(includeDismissed = false, memoryType?: MemoryType | null): Promise<MemoryItem[]> {
    const params = new URLSearchParams();
    if (includeDismissed) params.set("include_dismissed", "true");
    if (memoryType) params.set("memory_type", memoryType);
    const qs = params.toString();
    return requestJson<MemoryItem[]>(`/api/v1/memories${qs ? `?${qs}` : ""}`);
  },

  generateMemories(): Promise<MemoryGenerateResult> {
    return requestJson<MemoryGenerateResult>("/api/v1/memories/generate", {
      method: "POST",
    });
  },

  getMemoryDetail(memoryId: string): Promise<MemoryDetail> {
    return requestJson<MemoryDetail>(`/api/v1/memories/${encodeURIComponent(memoryId)}`);
  },

  updateMemory(
    memoryId: string,
    patch: {
      title?: string;
      subtitle?: string | null;
      start_date?: string | null;
      end_date?: string | null;
      cover_media_id?: string | null;
      is_dismissed?: boolean;
    },
  ): Promise<MemoryItem> {
    return requestJson<MemoryItem>(`/api/v1/memories/${encodeURIComponent(memoryId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  removeMemoryItem(memoryId: string, mediaId: string): Promise<void> {
    return requestJson<void>(
      `/api/v1/memories/${encodeURIComponent(memoryId)}/items/${encodeURIComponent(mediaId)}`,
      { method: "DELETE" },
    );
  },

  // --- Backups, Portable Export & Maintenance Center (Milestone 6) ---

  getHealthReport(): Promise<MaintenanceHealthReport> {
    return requestJson<MaintenanceHealthReport>("/api/v1/maintenance/health-report");
  },

  listBackups(): Promise<BackupSnapshot[]> {
    return requestJson<BackupSnapshot[]>("/api/v1/maintenance/backups");
  },

  createBackup(reason = "manual"): Promise<BackupSnapshot> {
    return requestJson<BackupSnapshot>("/api/v1/maintenance/backups", {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  },

  restoreBackup(filename: string): Promise<BackupRestoreResult> {
    return requestJson<BackupRestoreResult>("/api/v1/maintenance/backups/restore", {
      method: "POST",
      body: JSON.stringify({ filename, confirm: true }),
    });
  },

  importCurationJson(payload: Record<string, unknown>): Promise<CurationImportResult> {
    return requestJson<CurationImportResult>("/api/v1/maintenance/import-curation", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  cleanupOrphanCache(): Promise<CacheCleanupResult> {
    return requestJson<CacheCleanupResult>("/api/v1/maintenance/cleanup-cache", {
      method: "POST",
    });
  },

  purgeMissingCatalog(): Promise<{ purged_items: number }> {
    return requestJson<{ purged_items: number }>("/api/v1/maintenance/purge-missing", {
      method: "POST",
    });
  },

  resetVectorIndexes(): Promise<{
    cleared_photo_vectors: number;
    cleared_video_keyframes: number;
  }> {
    return requestJson("/api/v1/maintenance/rebuild-vectors", {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
  },

  optimizeDatabase(): Promise<OptimizeDbResult> {
    return requestJson<OptimizeDbResult>("/api/v1/maintenance/optimize-db", {
      method: "POST",
    });
  },

  pickFolder(): Promise<FolderPickResult> {
    return requestJson<FolderPickResult>("/api/v1/system/pick-folder", {
      method: "POST",
    });
  },

  shutdown(): Promise<{ status: string }> {
    return requestJson<{ status: string }>("/api/v1/system/shutdown", {
      method: "POST",
    });
  },

  connectEvents(
    onEvent: (event: EngineEvent) => void,
    onStateChange: (connected: boolean) => void,
  ): () => void {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/api/v1/events`;

    let socket: WebSocket | null = null;
    let closedByCaller = false;
    let retryTimer: number | null = null;

    const connect = () => {
      if (closedByCaller) return;
      socket = new WebSocket(wsUrl);

      socket.onopen = () => onStateChange(true);
      socket.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(String(msg.data)) as EngineEvent;
          onEvent(parsed);
        } catch {
          // Ignore malformed frame
        }
      };
      socket.onclose = () => {
        onStateChange(false);
        if (!closedByCaller) {
          retryTimer = window.setTimeout(connect, 2500);
        }
      };
      socket.onerror = () => {
        socket?.close();
      };
    };

    connect();

    return () => {
      closedByCaller = true;
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
      }
      socket?.close();
    };
  },
};
