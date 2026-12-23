import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Copy, RefreshCw, ShieldAlert, Trash2 } from "lucide-react";
import { engineApi, mediaThumbUrl } from "../api/client";
import type {
  DuplicateGroup,
  DuplicateMatchType,
  DuplicateScanResult,
  SafeDeleteMode,
} from "../api/types";
import { useElapsedSeconds } from "../hooks/useElapsedSeconds";
import { formatElapsed } from "../utils/formatEta";

interface DuplicatesViewProps {
  safeDeleteMode: SafeDeleteMode;
  onLibraryChanged: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function DuplicatesView({
  safeDeleteMode,
  onLibraryChanged,
}: DuplicatesViewProps) {
  const [groups, setGroups] = useState<DuplicateGroup[]>([]);
  const [matchFilter, setMatchFilter] = useState<DuplicateMatchType | "">("");
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const scanElapsed = useElapsedSeconds(scanning);
  const [summary, setSummary] = useState<DuplicateScanResult | null>(null);
  const [confirmMediaId, setConfirmMediaId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  const loadGroups = useCallback(async () => {
    setLoading(true);
    try {
      const data = await engineApi.listDuplicates(matchFilter || null);
      setGroups(data);
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoading(false);
    }
  }, [matchFilter]);

  useEffect(() => {
    void loadGroups();
  }, [loadGroups]);

  const handleScan = async () => {
    setScanning(true);
    setMessage(null);
    try {
      const res = await engineApi.scanDuplicates(8);
      setSummary(res);
      await loadGroups();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Scan complete: ${res.exact_groups} exact group(s), ${res.near_groups} visually similar group(s) (${res.dismissed_preserved} dismissed preserved).`,
      });
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setScanning(false);
    }
  };

  const handleDismiss = async (groupId: string) => {
    setBusyId(groupId);
    setMessage(null);
    try {
      await engineApi.dismissDuplicateGroup(groupId);
      await loadGroups();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: "Group dismissed — both files kept and this pair will not be flagged again.",
      });
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleSafeDelete = async (mediaId: string, fileName: string) => {
    setBusyId(mediaId);
    setMessage(null);
    try {
      const res = await engineApi.deleteOriginal(mediaId);
      setConfirmMediaId(null);
      await loadGroups();
      onLibraryChanged();
      const destLabel =
        res.mode === "quarantine"
          ? `30-day App Quarantine (${res.quarantine_path ?? ""})`
          : "Windows Recycle Bin";
      setMessage({
        kind: "success",
        text: `Moved "${fileName}" safely to ${destLabel} and logged in audit history.`,
      });
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusyId(null);
    }
  };

  const trashLabel =
    safeDeleteMode === "quarantine" ? "Move to Quarantine" : "Move to Recycle Bin";

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Duplicate Review</h1>
          <p className="page-subtitle">
            Review byte-for-byte exact copies (SHA-256) and visually similar shots (64-bit
            perceptual hash). Nothing is ever auto-deleted.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void handleScan()}
          disabled={scanning}
        >
          <RefreshCw size={15} className={scanning ? "spin" : ""} aria-hidden="true" />
          {scanning
            ? scanElapsed >= 1
              ? `Scanning... (${formatElapsed(scanElapsed)})`
              : "Scanning..."
            : "Scan for Duplicates"}
        </button>
      </header>

      <div className="duplicate-toolbar">
        <div className="filter-pills" role="group" aria-label="Duplicate match type">
          {(
            [
              ["", "All Open"],
              ["exact", "Exact Matches"],
              ["near", "Similar Photos"],
            ] as const
          ).map(([val, label]) => (
            <button
              key={label}
              type="button"
              className={`filter-pill ${matchFilter === val ? "active" : ""}`}
              onClick={() => setMatchFilter(val)}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="banner-inline-note">
          <ShieldAlert size={15} aria-hidden="true" />
          Safe delete mode:{" "}
          <strong>
            {safeDeleteMode === "quarantine" ? "30-Day Quarantine" : "Windows Recycle Bin"}
          </strong>
        </div>
      </div>

      {message && (
        <div
          className={`banner ${message.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {message.text}
        </div>
      )}

      {loading ? (
        <div className="card empty-state">Loading duplicate groups...</div>
      ) : groups.length === 0 ? (
        <div className="card empty-state">
          <Copy size={32} aria-hidden="true" />
          <strong>No open duplicate groups.</strong>
          <span>
            {summary
              ? "Your library looks clean! Dismissed groups remain hidden."
              : 'Click "Scan for Duplicates" above to check for identical or similar photos across all sources.'}
          </span>
        </div>
      ) : (
        <div className="duplicate-groups-list">
          {groups.map((group) => (
            <section key={group.id} className="card duplicate-group-card">
              <div className="duplicate-group-header">
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span
                    className={`pill ${group.match_type === "exact" ? "pill-offline" : "pill-online"}`}
                  >
                    {group.match_type === "exact" ? "EXACT MATCH (SHA-256)" : "SIMILAR PHOTOS"}
                  </span>
                  <span className="card-subtitle">{group.items.length} copies found</span>
                </div>

                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void handleDismiss(group.id)}
                  disabled={busyId === group.id}
                >
                  <CheckCircle2 size={14} aria-hidden="true" />
                  Keep All (Dismiss)
                </button>
              </div>

              <div className="duplicate-members-grid">
                {group.items.map((member) => {
                  const m = member.media;
                  const confirming = confirmMediaId === m.id;
                  const isOffline = m.availability === "offline" || m.source_status === "offline";

                  return (
                    <article
                      key={m.id}
                      className={`duplicate-member ${member.is_recommended_keep ? "recommended" : ""}`}
                    >
                      <div className="duplicate-thumb-wrap">
                        {m.has_thumb_sm ? (
                          <img src={mediaThumbUrl(m.id, "sm")} alt={m.file_name} loading="lazy" />
                        ) : (
                          <div className="photo-tile-fallback">{m.file_name}</div>
                        )}
                        {member.is_recommended_keep && (
                          <span className="dup-keep-badge">Recommended Keep</span>
                        )}
                        <span className="dup-sim-badge">
                          {Math.round(member.similarity_score * 100)}% match
                        </span>
                      </div>

                      <div className="duplicate-member-info">
                        <div className="dup-filename" title={m.file_name}>
                          {m.file_name}
                        </div>
                        <div className="dup-path" title={`${m.source_name}/${m.relative_path}`}>
                          <strong>{m.source_name}</strong> / {m.relative_path}
                        </div>
                        <div className="dup-stats">
                          {m.width && m.height ? `${m.width}×${m.height}` : "—"} •{" "}
                          {formatBytes(m.size_bytes)}
                          {member.blur_score !== null
                            ? ` • Sharpness ${Math.round(member.blur_score)}`
                            : ""}
                        </div>
                      </div>

                      <div className="duplicate-member-actions">
                        {confirming ? (
                          <div className="confirm-row">
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              disabled={busyId === m.id}
                              onClick={() => void handleSafeDelete(m.id, m.file_name)}
                            >
                              {busyId === m.id ? "Moving..." : "Confirm Trash"}
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setConfirmMediaId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger-ghost"
                            disabled={isOffline || busyId !== null}
                            onClick={() => setConfirmMediaId(m.id)}
                            title={
                              isOffline
                                ? "Reconnect drive to safely delete this copy"
                                : trashLabel
                            }
                          >
                            <Trash2 size={14} aria-hidden="true" />
                            {isOffline ? "Source Offline" : trashLabel}
                          </button>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
