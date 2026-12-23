import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  Pause,
  Play,
  RefreshCw,
  X,
} from "lucide-react";
import type { SyncStatus } from "../api/types";
import { buildEtaSummaryLine, formatProgressPercent } from "../utils/formatEta";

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

  const discovered = sync.stats.files_discovered;
  const processed = sync.stats.files_processed;
  const stage = sync.stats.stage ?? "processing";
  const pct = discovered > 0 ? Math.min(100, Math.round((processed / discovered) * 100)) : 0;
  const pctLabel = formatProgressPercent(processed, discovered);
  const srcName = sync.stats.current_source ?? "library";

  const isDiscovering = stage === "discovering" && sync.state === "running";
  const isFinalizing = stage === "finalizing" && sync.state === "running";
  const isProcessing = stage === "processing";

  const etaLine = buildEtaSummaryLine({
    state: sync.state,
    stage,
    elapsedSeconds: sync.stats.elapsed_seconds,
    etaSeconds: sync.stats.eta_seconds,
    itemsPerSecond: sync.stats.items_per_second,
    estimatedFinishAt: sync.stats.estimated_finish_at,
    unit: "files",
    estimatable: isProcessing && (sync.stats.stage_total ?? 0) > 0,
  });

  let runningTitle = `Syncing ${srcName}... (${processed.toLocaleString()}/${discovered.toLocaleString()} • ${pctLabel})`;
  if (isDiscovering) {
    runningTitle = `Discovering files in ${srcName}... (${discovered.toLocaleString()} found)`;
  } else if (stage === "scanning") {
    runningTitle = `Checking unchanged files in ${srcName}... (${processed.toLocaleString()}/${discovered.toLocaleString()})`;
  } else if (isFinalizing) {
    runningTitle = `Finalizing Live Photos & offline locations in ${srcName}...`;
  }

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
              {sync.state === "running" && runningTitle}
              {sync.state === "paused" &&
                `Sync paused on ${srcName} (${processed.toLocaleString()}/${discovered.toLocaleString()} • ${pctLabel})`}
              {sync.state === "cancelling" && "Stopping sync safely..."}
              {sync.state === "completed" &&
                `Last sync complete — ${sync.stats.added.toLocaleString()} added, ${sync.stats.moved.toLocaleString()} moved, ${sync.stats.unchanged.toLocaleString()} unchanged`}
              {sync.state === "failed" && `Sync failed: ${sync.last_error ?? "Unknown error"}`}
            </div>
            <div className="sync-bar-meta">
              Sources: {sync.stats.sources_completed}/{sync.stats.sources_total}
              {sync.stats.sources_offline > 0 ? ` (${sync.stats.sources_offline} offline)` : ""}
              {" • "}Thumbs: {sync.stats.thumbnails_generated.toLocaleString()}
              {sync.stats.missing > 0 ? ` • Missing: ${sync.stats.missing.toLocaleString()}` : ""}
            </div>
            {etaLine && (
              <div className="job-eta-line">
                <Clock size={12} aria-hidden="true" />
                <span>{etaLine}</span>
              </div>
            )}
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
        <div
          className="sync-progress-track"
          role="progressbar"
          aria-valuenow={isDiscovering ? undefined : pct}
          aria-valuemax={100}
        >
          <div
            className={`sync-progress-fill ${discovered === 0 || isDiscovering ? "indeterminate" : ""}`}
            style={{ width: discovered > 0 && !isDiscovering ? `${Math.max(2, pct)}%` : "35%" }}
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
