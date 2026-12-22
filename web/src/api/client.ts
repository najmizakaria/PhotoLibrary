import type {
  EngineEvent,
  EngineStatus,
  FolderPickResult,
  MediaDetail,
  MediaListResponse,
  MediaSource,
  MediaType,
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

  unregisterSource(sourceId: string): Promise<void> {
    return requestJson<void>(`/api/v1/sources/${encodeURIComponent(sourceId)}`, {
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
  }): Promise<MediaListResponse> {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    if (params.source_id) query.set("source_id", params.source_id);
    if (params.media_type) query.set("media_type", params.media_type);
    if (params.year_month) query.set("year_month", params.year_month);
    if (params.search && params.search.trim()) query.set("search", params.search.trim());
    const qs = query.toString();
    return requestJson<MediaListResponse>(qs ? `/api/v1/media?${qs}` : "/api/v1/media");
  },

  listMediaBuckets(params: {
    source_id?: string | null;
    media_type?: MediaType | null;
  }): Promise<TimelineBucket[]> {
    const query = new URLSearchParams();
    if (params.source_id) query.set("source_id", params.source_id);
    if (params.media_type) query.set("media_type", params.media_type);
    const qs = query.toString();
    return requestJson<TimelineBucket[]>(
      qs ? `/api/v1/media/buckets?${qs}` : "/api/v1/media/buckets",
    );
  },

  getMediaDetail(mediaId: string): Promise<MediaDetail> {
    return requestJson<MediaDetail>(`/api/v1/media/${encodeURIComponent(mediaId)}`);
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
