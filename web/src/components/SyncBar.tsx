import { useState } from "react";
import { AlertTriangle, ChevronDown, ChevronUp, Pause, Play, RefreshCw, X } from "lucide-react";
import type { SyncStatus } from "../api/types";

interface SyncBarProps {
  sync: SyncStatus;
  onPause: () => void;
  onResume: () => void;
  onCancel: () => void;
}

export function SyncBar({ sync, onPause, onResume, onCancel }: SyncBarProps) {
  const [showErrors, setShowErrors] = useState(false);

  const isActive =
    sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";
  const hasErrors = sync.stats.errors_count > 0 || sync.state === "failed";

  if (!isActive && !hasErrors && sync.state !== "completed") {
    return null;
  }

  // Keep bar compact after clean completion with no changes only if just finished
  const discovered = sync.stats.files_discovered;
  const processed = sync.stats.files_processed;
  const pct = discovered > 0 ? Math.min(100, Math.round((processed / discovered) * 100)) : 0;

  return (
    <section
      className={`sync-bar ${sync.state === "failed" ? "sync-bar-error" : ""}`}
      aria-live="polite"
    >
      <div className="sync-bar-top">
        <div className="sync-bar-status">
          {isActive ? (
            <RefreshCw
              size={16}
              className={sync.state === "running" ? "spin" : ""}
              aria-hidden="true"
            />
          ) : hasErrors ? (
            <AlertTriangle size={16} aria-hidden="true" />
          ) : null}

          <div>
            <div className="sync-bar-title">
              {sync.state === "running" &&
                `Syncing ${sync.stats.current_source ?? "library"}... (${processed}/${discovered})`}
              {sync.state === "paused" &&
                `Sync paused on ${sync.stats.current_source ?? "library"} (${processed}/${discovered})`}
              {sync.state === "cancelling" && "Stopping sync safely..."}
              {sync.state === "completed" &&
                `Last sync complete — ${sync.stats.added} added, ${sync.stats.moved} moved, ${sync.stats.unchanged} unchanged`}
              {sync.state === "failed" && `Sync failed: ${sync.last_error ?? "Unknown error"}`}
            </div>
            <div className="sync-bar-meta">
              Sources: {sync.stats.sources_completed}/{sync.stats.sources_total}
              {sync.stats.sources_offline > 0 ? ` (${sync.stats.sources_offline} offline)` : ""}
              {" • "}Thumbs: {sync.stats.thumbnails_generated}
              {sync.stats.missing > 0 ? ` • Missing: ${sync.stats.missing}` : ""}
            </div>
          </div>
        </div>

        <div className="sync-bar-actions">
          {sync.stats.errors_count > 0 && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowErrors((prev) => !prev)}
            >
              <AlertTriangle size={14} aria-hidden="true" />
              {sync.stats.errors_count} Needs Attention
              {showErrors ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
            </button>
          )}
          {sync.state === "running" && (
            <button type="button" className="btn btn-sm" onClick={onPause}>
              <Pause size={14} aria-hidden="true" />
              Pause
            </button>
          )}
          {sync.state === "paused" && (
            <button type="button" className="btn btn-sm btn-primary" onClick={onResume}>
              <Play size={14} aria-hidden="true" />
              Resume
            </button>
          )}
          {(sync.state === "running" || sync.state === "paused") && (
            <button type="button" className="btn btn-sm" onClick={onCancel}>
              <X size={14} aria-hidden="true" />
              Cancel
            </button>
          )}
        </div>
      </div>

      {isActive && (
        <div className="sync-progress-track" role="progressbar" aria-valuenow={pct} aria-valuemax={100}>
          <div
            className={`sync-progress-fill ${discovered === 0 ? "indeterminate" : ""}`}
            style={{ width: discovered > 0 ? `${pct}%` : "35%" }}
          />
        </div>
      )}

      {showErrors && sync.stats.recent_errors.length > 0 && (
        <div className="sync-error-list">
          {sync.stats.recent_errors.map((err, idx) => (
            <div key={`${err.ts}-${idx}`} className="sync-error-row">
              <strong>
                {err.source_name}/{err.relative_path}
              </strong>
              <span>{err.error}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
