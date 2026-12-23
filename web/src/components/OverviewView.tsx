import {
  Folders,
  Image as ImageIcon,
  Images,
  RefreshCw,
  ShieldCheck,
  Users,
} from "lucide-react";
import type { EngineStatus } from "../api/types";

interface OverviewViewProps {
  status: EngineStatus;
  wsConnected: boolean;
  lastEventType: string | null;
  lastHeartbeatAt: string | null;
  busy: boolean;
  onRefresh: () => void;
  onSyncAll: () => void;
}

export function OverviewView({
  status,
  wsConnected,
  lastEventType,
  lastHeartbeatAt,
  busy,
  onRefresh,
  onSyncAll,
}: OverviewViewProps) {
  const { catalog, tools } = status;
  const isSyncActive =
    status.sync.state === "running" || status.sync.state === "paused";

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Library Overview</h1>
          <p className="page-subtitle">
            Local-first multi-source gallery, hybrid AI search, privacy-first People, Memories,
            video intelligence, and automated backups.
          </p>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <button
            type="button"
            className="btn"
            onClick={onRefresh}
            disabled={busy}
          >
            <RefreshCw size={16} aria-hidden="true" />
            Refresh
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={onSyncAll}
            disabled={isSyncActive || catalog.sources_count === 0}
          >
            <RefreshCw size={16} className={isSyncActive ? "spin" : ""} aria-hidden="true" />
            {isSyncActive ? "Syncing..." : "Sync Library"}
          </button>
        </div>
      </header>

      <section className="metrics-grid" aria-label="Library summary">
        <article className="metric-card">
          <Folders size={22} className="metric-icon" aria-hidden="true" />
          <div className="metric-value">{catalog.sources_count}</div>
          <div className="metric-label">Registered Sources</div>
        </article>
        <article className="metric-card">
          <ImageIcon size={22} className="metric-icon" aria-hidden="true" />
          <div className="metric-value">{catalog.media_count.toLocaleString()}</div>
          <div className="metric-label">Indexed Media</div>
        </article>
        <article className="metric-card">
          <Images size={22} className="metric-icon" aria-hidden="true" />
          <div className="metric-value">{catalog.albums_count}</div>
          <div className="metric-label">Virtual Albums</div>
        </article>
        <article className="metric-card">
          <Users size={22} className="metric-icon" aria-hidden="true" />
          <div className="metric-value">{catalog.people_count}</div>
          <div className="metric-label">People Groups</div>
        </article>
      </section>

      <section className="card" aria-labelledby="telemetry-heading">
        <h2 id="telemetry-heading" className="card-title">
          Local Engine Telemetry
        </h2>
        <p className="card-subtitle">
          100% local loopback process — zero cloud uploads, zero external telemetry.
        </p>

        <div className="kv-list">
          <div className="kv-row">
            <span className="kv-key">Engine Version</span>
            <span className="kv-value">
              v{status.version} (PID {status.pid})
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Loopback Origin</span>
            <span className="kv-value">{window.location.origin} (HttpOnly Session Auth)</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">SQLite Catalog</span>
            <span className="kv-value">
              Schema v{catalog.schema_version} • Journal: {catalog.journal_mode.toUpperCase()} • FTS5 Ready
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Media Helpers</span>
            <span className="kv-value">
              HEIF/iPhone: {tools.heif_pillow ? "Ready" : "Unavailable"} • FFmpeg:{" "}
              {tools.ffmpeg ? "Detected" : "Optional (not on PATH)"} • ExifTool:{" "}
              {tools.exiftool ? "Detected" : "Optional (Pillow EXIF active)"}
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Database Path</span>
            <span className="kv-value">{status.database_path}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Thumbnail Cache</span>
            <span className="kv-value">{status.thumbnails_dir}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Live WebSocket</span>
            <span className="kv-value">
              {wsConnected ? "Connected" : "Reconnecting..."} • Last event:{" "}
              {lastEventType ?? "waiting"}
              {lastHeartbeatAt ? ` (${new Date(lastHeartbeatAt).toLocaleTimeString()})` : ""}
            </span>
          </div>
        </div>
      </section>

      <div className="banner banner-info" role="note">
        <ShieldCheck size={20} style={{ flexShrink: 0, marginTop: 2 }} aria-hidden="true" />
        <div>
          <strong>Non-Destructive Guarantee Active:</strong> Original photos and videos remain
          strictly read-only inside their source folders (such as <code>Device1</code>,{" "}
          <code>Device2</code>, and <code>Drive3</code>). All catalog metadata, thumbnails, and AI
          indexes stay isolated inside your AppData folder.
        </div>
      </div>
    </div>
  );
}
