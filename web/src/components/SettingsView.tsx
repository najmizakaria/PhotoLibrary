import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  Archive,
  CheckCircle2,
  Database,
  Download,
  HardDrive,
  Moon,
  RefreshCw,
  RotateCcw,
  Scale,
  ShieldAlert,
  Trash2,
  Upload,
  Wrench,
  Zap,
} from "lucide-react";
import { engineApi } from "../api/client";
import type {
  BackupSnapshot,
  MaintenanceHealthReport,
  ResourceProfile,
  SafeDeleteMode,
  UserSettings,
} from "../api/types";
import { useElapsedSeconds } from "../hooks/useElapsedSeconds";
import { formatElapsed } from "../utils/formatEta";

interface SettingsViewProps {
  settings: UserSettings;
  busy: boolean;
  feedback: { kind: "success" | "error"; text: string } | null;
  onUpdate: (patch: Partial<UserSettings>) => Promise<void>;
  onLibraryChanged: () => void;
}

const PROFILES: Array<{
  id: ResourceProfile;
  label: string;
  icon: typeof Moon;
}> = [
  { id: "quiet", label: "Quiet", icon: Moon },
  { id: "balanced", label: "Balanced", icon: Scale },
  { id: "turbo", label: "Turbo", icon: Zap },
];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function SettingsView({
  settings,
  busy,
  feedback,
  onUpdate,
  onLibraryChanged,
}: SettingsViewProps) {
  const [backups, setBackups] = useState<BackupSnapshot[]>([]);
  const [health, setHealth] = useState<MaintenanceHealthReport | null>(null);
  const [maintBusy, setMaintBusy] = useState(false);
  const maintElapsed = useElapsedSeconds(maintBusy);
  const [maintMsg, setMaintMsg] = useState<{ kind: "success" | "error"; text: string } | null>(
    null,
  );
  const [confirmRestore, setConfirmRestore] = useState<string | null>(null);
  const [confirmResetVectors, setConfirmResetVectors] = useState(false);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  const loadMaintenance = useCallback(async () => {
    setMaintBusy(true);
    try {
      const [snaps, report] = await Promise.all([
        engineApi.listBackups(),
        engineApi.getHealthReport(),
      ]);
      setBackups(snaps);
      setHealth(report);
    } catch (err) {
      setMaintMsg({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setMaintBusy(false);
    }
  }, []);

  useEffect(() => {
    void loadMaintenance();
  }, [loadMaintenance]);

  const handleCreateBackup = async () => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const snap = await engineApi.createBackup("manual");
      await loadMaintenance();
      setMaintMsg({
        kind: "success",
        text: `Created verified SQLite backup "${snap.filename}" (${formatBytes(snap.size_bytes)}).`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const handleRestoreBackup = async (filename: string) => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const res = await engineApi.restoreBackup(filename);
      setConfirmRestore(null);
      await loadMaintenance();
      onLibraryChanged();
      setMaintMsg({
        kind: "success",
        text: `Restored "${res.restored_from}" (${res.media_count.toLocaleString()} items, ${res.albums_count} albums, ${res.people_count} people). Safety snapshot saved as ${res.safety_backup}.`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const handleExportCuration = () => {
    window.location.href = "/api/v1/maintenance/export-curation";
  };

  const handleImportCurationFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const parsed = JSON.parse(await file.text()) as Record<string, unknown>;
      const res = await engineApi.importCurationJson(parsed);
      onLibraryChanged();
      await loadMaintenance();
      setMaintMsg({
        kind: "success",
        text: `Imported curation: ${res.media_updated} item override(s), ${res.albums_imported} new album(s), ${res.album_links_added} album link(s), ${res.memories_updated} memory edit(s).`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      if (importInputRef.current) importInputRef.current.value = "";
      setMaintBusy(false);
    }
  };

  const handleCleanupCache = async () => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const res = await engineApi.cleanupOrphanCache();
      await loadMaintenance();
      setMaintMsg({
        kind: "success",
        text: `Cleaned ${res.removed_files} orphan cache file(s) and ${res.quarantine_removed} expired quarantine file(s), reclaiming ${formatBytes(res.reclaimed_bytes)}.`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const handlePurgeMissing = async () => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const res = await engineApi.purgeMissingCatalog();
      await loadMaintenance();
      onLibraryChanged();
      setMaintMsg({
        kind: "success",
        text: `Purged ${res.purged_items.toLocaleString()} stale missing/trashed catalog record(s). Original files untouched.`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const handleOptimizeDb = async () => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const res = await engineApi.optimizeDatabase();
      await loadMaintenance();
      setMaintMsg({
        kind: "success",
        text: `Database optimized & compacted (${formatBytes(res.before_bytes)} → ${formatBytes(res.after_bytes)}, saved ${formatBytes(res.saved_bytes)}).`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const handleResetVectors = async () => {
    setMaintBusy(true);
    setMaintMsg(null);
    try {
      const res = await engineApi.resetVectorIndexes();
      setConfirmResetVectors(false);
      await loadMaintenance();
      onLibraryChanged();
      setMaintMsg({
        kind: "success",
        text: `Cleared ${res.cleared_photo_vectors} photo vector(s) & ${res.cleared_video_keyframes} video keyframe(s). Run Visual AI / Video indexing in AI Search to rebuild.`,
      });
    } catch (err) {
      setMaintMsg({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setMaintBusy(false);
    }
  };

  const totalAppDataBytes = health
    ? Object.values(health.storage).reduce((acc, v) => acc + v, 0)
    : 0;

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Settings, Backups &amp; Maintenance</h1>
          <p className="page-subtitle">
            Control local AI throttling, privacy, automated SQLite snapshots, portable curation
            export, and catalog maintenance.
          </p>
        </div>
      </header>

      <section className="card">
        <h2 className="card-title">Background Compute &amp; Privacy</h2>
        <p className="card-subtitle">
          Current worker thread cap: <strong>{settings.max_worker_threads} thread(s)</strong>
        </p>

        <div className="segmented" role="group" aria-label="Background compute profile">
          {PROFILES.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              aria-pressed={settings.resource_profile === id}
              disabled={busy}
              onClick={() => onUpdate({ resource_profile: id })}
            >
              <Icon size={15} aria-hidden="true" />
              {label}
            </button>
          ))}
        </div>

        <div style={{ marginTop: 22 }}>
          <div className="setting-row">
            <div>
              <div className="setting-title">Pause Background AI on Battery</div>
              <div className="setting-desc">
                Suspends heavy embedding and face clustering tasks automatically when unplugged.
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={settings.pause_on_battery}
              aria-label="Pause Background AI on Battery"
              className="toggle"
              disabled={busy}
              onClick={() => onUpdate({ pause_on_battery: !settings.pause_on_battery })}
            >
              <span className="toggle-thumb" />
            </button>
          </div>

          <div className="setting-row">
            <div>
              <div className="setting-title">Local Face Recognition (Biometrics)</div>
              <div className="setting-desc">
                All face embeddings remain strictly local and encrypted via Windows DPAPI +
                AES-256-GCM.
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={settings.biometrics_enabled}
              aria-label="Local Face Recognition"
              className="toggle"
              disabled={busy}
              onClick={() => onUpdate({ biometrics_enabled: !settings.biometrics_enabled })}
            >
              <span className="toggle-thumb" />
            </button>
          </div>

          <div className="setting-row">
            <div>
              <label htmlFor="safe-delete-mode" className="setting-title">
                Safe Original Deletion Mode
              </label>
              <div className="setting-desc">
                Explicit original deletes never permanently erase files immediately.
              </div>
            </div>
            <div style={{ width: 220, flexShrink: 0 }}>
              <select
                id="safe-delete-mode"
                className="select"
                value={settings.safe_delete_mode}
                disabled={busy}
                onChange={(e) =>
                  onUpdate({ safe_delete_mode: e.target.value as SafeDeleteMode })
                }
              >
                <option value="recycle_bin">Windows Recycle Bin</option>
                <option value="quarantine">30-Day App Quarantine</option>
              </select>
            </div>
          </div>
        </div>
      </section>

      {feedback && (
        <div
          className={`banner ${feedback.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </div>
      )}

      {maintMsg && (
        <div
          className={`banner ${maintMsg.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {maintMsg.text}
        </div>
      )}

      {/* Milestone 6: Automated Backups & Portable Curation Export/Import */}
      <section className="card">
        <div className="ai-control-header">
          <div>
            <h2 className="card-title">Automated Catalog Backups &amp; Portable Export</h2>
            <p className="card-subtitle">
              Online compressed SQLite snapshots protect all albums, people names, sibling locks,
              favorites, and memory edits (excludes regenerable thumbnails/vectors).
            </p>
          </div>
          <div className="ai-control-buttons">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={maintBusy}
              onClick={() => void handleCreateBackup()}
            >
              <Archive size={14} aria-hidden="true" />
              Create Snapshot Now
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={maintBusy}
              onClick={handleExportCuration}
              title="Download portable JSON of albums, favorites, captions, people & memory edits"
            >
              <Download size={14} aria-hidden="true" />
              Export Curation JSON
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={maintBusy}
              onClick={() => importInputRef.current?.click()}
            >
              <Upload size={14} aria-hidden="true" />
              Import Curation JSON
            </button>
            <input
              ref={importInputRef}
              type="file"
              accept="application/json,.json"
              style={{ display: "none" }}
              onChange={(e) => void handleImportCurationFile(e)}
            />
          </div>
        </div>

        {backups.length === 0 ? (
          <p className="card-subtitle" style={{ marginTop: 12 }}>
            No backup snapshots yet. PhotoLibrary takes automatic daily backups once media is
            indexed, or click <strong>Create Snapshot Now</strong>.
          </p>
        ) : (
          <div className="backup-list">
            {backups.map((snap) => (
              <div key={snap.filename} className="backup-row">
                <div style={{ minWidth: 0 }}>
                  <div className="backup-name">
                    {snap.filename} <span className="nav-pill">{snap.reason}</span>
                  </div>
                  <div className="card-subtitle">
                    {new Date(snap.created_at).toLocaleString()} • {formatBytes(snap.size_bytes)}
                    {snap.media_count !== null ? ` • ${snap.media_count.toLocaleString()} items` : ""}
                    {snap.albums_count !== null ? ` • ${snap.albums_count} albums` : ""}
                    {snap.people_count !== null ? ` • ${snap.people_count} people` : ""}
                  </div>
                </div>
                <div>
                  {confirmRestore === snap.filename ? (
                    <div className="confirm-row">
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={maintBusy}
                        onClick={() => void handleRestoreBackup(snap.filename)}
                      >
                        Confirm Restore
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => setConfirmRestore(null)}
                      >
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={maintBusy}
                      onClick={() => setConfirmRestore(snap.filename)}
                    >
                      <RotateCcw size={13} aria-hidden="true" />
                      Restore
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Milestone 6: Maintenance & Repair Center */}
      <section className="card">
        {maintBusy && maintElapsed >= 1 && (
          <div className="banner banner-info" style={{ marginBottom: 12 }} role="status">
            <RefreshCw size={15} className="spin" aria-hidden="true" />
            <span>Running maintenance task... Elapsed {formatElapsed(maintElapsed)}</span>
          </div>
        )}
        <div className="ai-control-header">
          <div>
            <h2 className="card-title">Maintenance &amp; Repair Center</h2>
            <div className="ai-hw-meta">
              {health && (
                <span className={`pill ${health.integrity_ok ? "pill-online" : "pill-offline"}`}>
                  {health.integrity_ok ? (
                    <CheckCircle2 size={12} aria-hidden="true" />
                  ) : (
                    <ShieldAlert size={12} aria-hidden="true" />
                  )}
                  SQLite Integrity: {health.integrity_ok ? "OK" : "Attention Needed"}
                </span>
              )}
              <span>
                AppData Total: <strong>{formatBytes(totalAppDataBytes)}</strong>
              </span>
              {health && (
                <span>
                  Orphan Cache: <strong>{health.orphan_cache_files}</strong> (
                  {formatBytes(health.orphan_cache_bytes)})
                </span>
              )}
              {health && (
                <span>
                  Missing / Trashed Rows:{" "}
                  <strong>
                    {(health.missing_catalog_count + health.trashed_catalog_count).toLocaleString()}
                  </strong>
                </span>
              )}
            </div>
          </div>

          <button
            type="button"
            className="btn btn-sm"
            disabled={maintBusy}
            onClick={() => void loadMaintenance()}
          >
            <RefreshCw size={14} className={maintBusy ? "spin" : ""} aria-hidden="true" />
            Run Health Check
          </button>
        </div>

        {health && (
          <>
            <div className="storage-grid">
              {(
                [
                  ["Database (WAL)", health.storage.database_bytes],
                  ["Backups", health.storage.backups_bytes],
                  ["Thumbnails", health.storage.thumbnails_bytes],
                  ["Video Previews", health.storage.video_previews_bytes],
                  ["Face Crops", health.storage.face_crops_bytes],
                  ["AI Vectors", health.storage.vectors_bytes],
                  ["AI Models", health.storage.models_bytes],
                  ["Quarantine", health.storage.quarantine_bytes],
                ] as const
              ).map(([label, bytes]) => (
                <div key={label} className="storage-tile">
                  <div className="storage-tile-label">
                    <HardDrive size={13} aria-hidden="true" />
                    {label}
                  </div>
                  <strong>{formatBytes(bytes)}</strong>
                </div>
              ))}
            </div>

            <div className="kv-list" style={{ marginTop: 14 }}>
              {health.models.map((m) => (
                <div key={m.relpath} className="kv-row">
                  <span className="kv-key">{m.name}</span>
                  <span className="kv-value">
                    {m.present
                      ? `Verified • ${formatBytes(m.size_bytes)} • SHA256 ${m.sha256_prefix}…`
                      : "Not downloaded yet (on-demand)"}
                  </span>
                </div>
              ))}
            </div>
          </>
        )}

        <div className="maintenance-actions-bar">
          <button
            type="button"
            className="btn btn-sm"
            disabled={maintBusy}
            onClick={() => void handleCleanupCache()}
          >
            <Wrench size={14} aria-hidden="true" />
            Clean Orphan Cache
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={
              maintBusy ||
              !health ||
              health.missing_catalog_count + health.trashed_catalog_count === 0
            }
            onClick={() => void handlePurgeMissing()}
            title="Remove catalog rows for files you already deleted from disk (never touches existing originals)"
          >
            <Trash2 size={14} aria-hidden="true" />
            Purge Missing Catalog Rows
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={maintBusy}
            onClick={() => void handleOptimizeDb()}
          >
            <Database size={14} aria-hidden="true" />
            Optimize &amp; Compact DB
          </button>

          {confirmResetVectors ? (
            <div className="confirm-row">
              <button
                type="button"
                className="btn btn-sm btn-danger"
                disabled={maintBusy}
                onClick={() => void handleResetVectors()}
              >
                Confirm Reset Vector Indexes
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setConfirmResetVectors(false)}
              >
                Cancel
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="btn btn-sm btn-danger-ghost"
              disabled={maintBusy}
              onClick={() => setConfirmResetVectors(true)}
            >
              Reset Vector Indexes (Model Rebuild)
            </button>
          )}
        </div>
      </section>
    </div>
  );
}
